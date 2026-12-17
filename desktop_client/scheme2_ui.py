"""Install the approved ``界面方案2`` presentation over the recovered V3 core.

The overlay deliberately keeps the core quote, attachment, confirmation and
export objects alive.  It changes their presentation and stores new row-local
editing state inside the existing draft-item JSON snapshots.
"""

from __future__ import annotations

from copy import deepcopy
from contextlib import ExitStack
from datetime import date
import hashlib
import html
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from uuid import uuid4
from types import MethodType
import zipfile
from decimal import Decimal
from progress_style import progress_color_style
from freight_state import self_made_weight, sync_item_freight, AUTO_FREIGHT_BASIS
from manufacturing_cost import manufacturing_cost_snapshot, has_manufacturing_cost, MANUFACTURING_BASIS
from tax_cost import with_tax_cost, has_tax_cost, TAX_COST_BASIS, TaxCostError
from profit_metrics import production_total, rate as profit_rate, percentage as profit_percentage, GROSS_TOOLTIP, NET_TOOLTIP, GROSS_MARGIN_BASIS
from standalone_attachment import is_standalone, ready as standalone_ready, update_item as update_standalone_item
from attachment_cost_allocation import COST_PARTS, with_cost_allocation, merge_attachment_details
from cost_detail_export import write_cost_detail_xlsx
from quote_request_context import check_quote_response, quote_request_is_current, retire_quote_request, settle_quote_request
from drawing_orientation import pdf_view_rotation
from recognition_first_pass import PageScan, page_scan_scope
from recognition_dimensions import (dimension_review_hint, parse_dimension_specification,
                                    reconcile_recognition_dimensions)

LOGGER = logging.getLogger("ai_quote.client")
ADD_PROGRESS_COMPACT_THRESHOLD = 650
ADD_PROGRESS_MIN_WIDTH = 110
ADD_PROGRESS_MAX_WIDTH = 460
ADD_PROGRESS_TEXT_PADDING = 30
SCROLLBAR_EXTENT = 15
SCROLLBAR_HANDLE_MIN_LENGTH = 30
SCROLLBAR_CORNER_RADIUS = 5
SCROLLBAR_COLORS = {
    "track": "#EEF0F3", "handle": "#A8B5C5",
    "hover": "#6E91BF", "pressed": "#2563EB",
}

from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QRect, QSettings, QSignalBlocker, QSize, QSizeF, QStandardPaths, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QDoubleValidator, QFont, QFontMetrics, QKeySequence, QPageLayout, QPainter, QPen, QShortcut, QTextCursor, QTextDocument, QTextFrameFormat, QTextOption
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from layout_refresh import (_fit_window_minimum_to_screen, _retire_quote_action_dock,
                            _ensure_quote_action_dock_host)
from wheel_edit_guard import install_wheel_edit_guard
from dropdown_style import ComboPopupDelegate as _SchemeComboItemDelegate
from quick_discount_rules import missing_management_costs, quick_discount_category, quick_freight_fee, QUICK_FREIGHT_BASIS
try:
    from quick_discount_rules import (PRICING_BASIS, money, money_sum, money_product, apply_management_fee,
                                     quick_attachment_line_amount, quick_discount_breakdown)
except ModuleNotFoundError:
    from .quick_discount_rules import (PRICING_BASIS, money, money_sum, money_product, apply_management_fee,
                                      quick_attachment_line_amount, quick_discount_breakdown)
from pypdf import PdfReader, PdfWriter

from attachment_category_browser import (COMPUTER_TRAY_MODEL_DEPTHS, SUPPORT_PLATE_MODELS,
    door_transformation_default_names, size_match_attachment_name, size_match_display_text,
    attachment_names_manual_only)
from material_prices import MATERIAL_PRICE_KEYS, STAINLESS_DEFAULT_PRICES, material_unit_price, migrate_material_prices
from ganged_cabinet_rules import DOOR_POSITION_COUNTS, door_counts_for_positions, door_positions_for_counts
from quote_configuration_remark import build_configuration_remark, source_configuration, configuration_remark_review_issues
from ui_typography import (
    AUXILIARY_PX,
    BODY_PX,
    FIELD_LABEL_PX,
    FONT_FAMILY_QSS,
    LABEL_PX,
    MEDIUM_WEIGHT,
    NAVIGATION_PX,
    PAGE_TITLE_PX,
    REGULAR_WEIGHT,
    SECTION_TITLE_PX,
    SEMIBOLD_WEIGHT,
    TABLE_PX,
)
try:
    from cost_adjustments import rescale_material_weight
except ModuleNotFoundError:  # Package import used by focused tests.
    from .cost_adjustments import rescale_material_weight


OPTION_ROUTE = 1
QUOTE_ROUTE = 2
COST_ROUTE = 3
DETAIL_ROUTE = 5
NAV_EXPANDED_WIDTH = 128
NAV_BUTTON_HEIGHT = 32
COST_SIDEBAR_WIDTH = 130
COMPANY_COMBO_HEIGHT = 56
SCHEME2_ACTION_DOCK_HEIGHT = 48
SCHEME2_ACTION_BUTTON_MIN_HEIGHT = 28
SCHEME2_ACTION_BUTTON_TEXT_PADDING = 8
SCHEME2_ACTION_DOCK_VERTICAL_MARGIN = 6
ATTACHMENT_ADD_METRICS = {"button_height": 44, "row_inset_x": 10, "row_inset_y": 8}
ATTACHMENT_SEARCH_HEIGHT = 36
QUOTE_COMPANY_FIELD_WIDTH = 420
QUOTE_REMARK_MIN_ROW_HEIGHT = 72
DRAWING_FOOTER_HEIGHT = 46
DRAWING_VERTICAL_CHROME = 118
DEFAULT_MATERIAL_DIFFERENCE_UNIT_PRICE = 25.0
from thickness_surcharge import amount as thickness_surcharge_amount, coefficient as thickness_surcharge_coefficient, explanation as thickness_surcharge_explanation


COEFFICIENT_FIELDS = (
    ("galvanized_price", "镀锌板价格", 4.55, 2),
    ("carbon_price", "碳钢价格", 4.20, 2),
    ("stainless_304_price", "不锈钢304价格", STAINLESS_DEFAULT_PRICES["SUS304"], 2),
    ("stainless_316_price", "不锈钢316价格", STAINLESS_DEFAULT_PRICES["SUS316"], 2),
    ("material_difference", "材料差价价格", DEFAULT_MATERIAL_DIFFERENCE_UNIT_PRICE, 2),
    ("waste_factor", "废料系数", 1.20, 1),
    ("labor_discount", "人工折扣", 1.00, 2),
    ("surface_price", "表面处理价格", 26.00, 2),
)
SURFACE_DEFAULT_PRICES = {"橘纹": 26.0, "平光": 30.0, "无": 0.0}
THICKNESS_COEFFICIENT_KEY = "thickness_surcharge_coefficient"
WORKBENCH_WINDOW_TITLE = "AI 双报价系统 · 2026.11.06.03"
ORDER_WORKSPACE_SUFFIX = ".aiquote"
ORDER_WORKSPACE_ROOT = Path(r"G:\gongsi\banjinxitong\板件后续二次修改")
HEADERS = (
    "序号", "名称", "产品", "尺寸", "数量", "已选附件", "附件面价", "固定报价", "材料差价", "折扣系数",
    "报价", "报价总价", "成本单价", "材料成本", "辅材成本", "人工成本",
    "附件成本", "喷涂费用", "管理费用", "运费", "成本总价",
    "毛利率", "自制件重量", "成本明细", "折扣面价", "净利率", "制造成本", "报价运费", "税费",
)
COST_DISPLAY_ORDER = (0, 1, 2, 3, 11, 12, 23, 24, 22, 14, 15, 16, 17, 4, 5, 6, 7, 8, 9, 10, 18, 19, 20, 21, 25, 26, 27, 28, 29)
COST_COLUMN_WIDTHS = (52, 140, 90, 160, 92, 100, 100, 100, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 92, 88, 100, 92, 92, 92, 92)
ATTACHMENT_DETAIL_COLUMN = 5
ATTACHMENT_FACE_PRICE_COLUMN = 6
FIXED_QUOTE_COLUMN = 7
DISCOUNTED_QUOTE_COLUMN = 24
NET_MARGIN_COLUMN = 25
MANUFACTURING_COLUMN = 26
QUICK_FREIGHT_COLUMN = 27
TAX_COST_COLUMN = 28
# The stored cost snapshot uses HEADERS as field names. Apply UI labels only to the displayed table.
COST_COLUMN_LABELS = {ATTACHMENT_DETAIL_COLUMN: "面价明细", QUICK_FREIGHT_COLUMN: "运费"}
COST_VISUAL_ORDER = (0, 1, 2, 3, 4, 5, 6, 8, 7, 24, 9, 10, 27, 11, 12, 13, 14, 26, 15, 16, 17, 18, 28, 19, 20, 21, 25, 22, 23)
COST_HEADER_GROUPS = (
    ("柜体信息", 0, 3), ("数量", 4, 4), ("报价结果", ATTACHMENT_DETAIL_COLUMN, 11),
    ("成本数据", 12, 20), ("利润率", 21, 21), ("自制件重量", 22, 22), ("操作", 23, 23),
)
COST_COLUMN_BACKGROUNDS = (
    "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF", "#FFFFFF", "#F5F6F8", "#F5F6F8",
    "#FFF7E6", "#FFF7E6", "#FFF7E6", "#FFF7E6", "#FFF7E6",
    "#F0F6FD", "#F0F6FD", "#F0F6FD", "#F0F6FD", "#F0F6FD", "#F0F6FD", "#F0F6FD", "#F0F6FD", "#F0F6FD",
    "#F5F0FA", "#ECF4F1", "#F5F6F8", "#FFF7E6", "#F5F0FA", "#F0F6FD", "#FFF7E6", "#F0F6FD",
)
COST_SELECTION_QUICK_COLUMNS = (3, 4, 5, 6, 7, 24, 9, 10, 27, 11)
COST_SELECTION_FORMULA_COLUMNS = (12, 8, 13, 14, 26, 15, 16, 17, 18, 28, 19, 20, 21, 25, 22)
COST_SELECTION_DETAIL_COLUMNS = COST_SELECTION_QUICK_COLUMNS + COST_SELECTION_FORMULA_COLUMNS
COST_SELECTION_METRICS = {
    'inset': 12, 'group_gap': 18, 'column_gap': 12, 'row_gap': 12,
    'label_gap': 4, 'heading_gap': 8, 'stack_width': 650, 'compact_width': 360,
}
DETAIL_COLUMN_WIDTHS = (72, 138, 125, 260, 78, 54, 80, 92, 70, 92, 150)
MONEY_COLUMNS = frozenset((6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 24, 26, 27, 28))
EDITABLE_COLUMNS = frozenset((1, 4, 9, 19, 27))
MATERIAL_DIFFERENCE_COLUMN = 8
ROLE_ROW = int(Qt.ItemDataRole.UserRole)
ROLE_DERIVED_SPEC = ROLE_ROW + 1
_STYLE_LENGTH_RULE = re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?)\s*(px|pt)", re.IGNORECASE)
GALVANIZED_MATERIAL_CODES = frozenset(("SGCC", "DX51D", "GI"))
THREE_ROW_BEAM_MODELS = ("JP760240", "JP760250", "JP760260", "JP760280", "JP760210")
COMPUTER_TRAY_MODELS = tuple(COMPUTER_TRAY_MODEL_DEPTHS)
ATTACHMENT_MODEL_OPTIONS = {
    "三排安装梁": THREE_ROW_BEAM_MODELS,
    "电脑托盘": COMPUTER_TRAY_MODELS,
    **SUPPORT_PLATE_MODELS,
}
LIGHT_SWITCH_OPTIONS = (
    "行程开关", "照明灯220V长款", "照明灯220V短款",
    "照明灯24V-0.28m", "照明灯24V-0.6m",
)


class _ClickableProgressBar(QProgressBar):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _GroupedCostHeader(QHeaderView):
    """Two-tier cost header: business groups above their leaf columns."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setMinimumHeight(76)

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width(), max(76, hint.height()))

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        top_height = 36
        bottom_height = max(36, self.height() - top_height)
        white_pen = QPen(QColor("#FFFFFF"), 1)
        painter.setPen(white_pen)
        painter.setFont(self.font())
        for title, first, last in COST_HEADER_GROUPS:
            sections = [section for section in range(first, last + 1) if not self.isSectionHidden(section)]
            if title == "报价结果":
                sections.extend((DISCOUNTED_QUOTE_COLUMN, QUICK_FREIGHT_COLUMN))
            elif title == '利润率':
                sections.append(NET_MARGIN_COLUMN)
            elif title == '成本数据':
                sections.extend((MANUFACTURING_COLUMN, TAX_COST_COLUMN))
            if not sections:
                continue
            left = min(self.sectionViewportPosition(section) for section in sections)
            right = max(self.sectionViewportPosition(section) + self.sectionSize(section) for section in sections)
            rect = QRect(left, 0, right - left, top_height)
            painter.fillRect(rect, QColor("#213F70"))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            painter.drawText(rect.adjusted(4, 2, -4, -2), Qt.AlignmentFlag.AlignCenter, title)
        for section in range(self.count()):
            if self.isSectionHidden(section):
                continue
            left = self.sectionViewportPosition(section)
            rect = QRect(left, top_height, self.sectionSize(section), bottom_height)
            painter.fillRect(rect, QColor("#1F65A8"))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            label = str(self.model().headerData(section, Qt.Orientation.Horizontal) or "")
            painter.drawText(
                rect.adjusted(4, 2, -4, -2),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                label,
            )


class _CostCellDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        # Paint the business-group color explicitly; QSS selection, hover and
        # alternating-row rules must never replace it.
        paint_option = QStyleOptionViewItem(option)
        brush = index.data(Qt.ItemDataRole.BackgroundRole)
        if not isinstance(brush, QBrush):
            brush = QBrush(QColor(COST_COLUMN_BACKGROUNDS[index.column()]))
        painter.fillRect(option.rect, brush)
        color = brush.color()
        paint_option.backgroundBrush = brush
        paint_option.palette.setColor(paint_option.palette.ColorRole.Base, color)
        paint_option.palette.setColor(paint_option.palette.ColorRole.AlternateBase, color)
        paint_option.state &= ~QStyle.StateFlag.State_HasFocus
        paint_option.state &= ~QStyle.StateFlag.State_MouseOver
        paint_option.features &= ~QStyleOptionViewItem.ViewItemFeature.Alternate
        super().paint(painter, paint_option, index)
        if index.column() == 4:
            painter.save()
            painter.setPen(QPen(QColor("#90A8C5"), 2))
            painter.drawLine(option.rect.topLeft(), option.rect.bottomLeft())
            painter.drawLine(option.rect.topRight(), option.rect.bottomRight())
            painter.restore()


class _ExportValidationWorker(QThread):
    succeeded = Signal()
    failed = Signal(str)

    def __init__(self, validation, parent=None):
        super().__init__(parent)
        self.validation = validation

    def run(self):
        try:
            self.validation()
            self.succeeded.emit()
        except Exception as error:
            self.failed.emit(str(error))


def _start_export_validation(window):
    worker = getattr(window, "_scheme2_export_validation_worker", None)
    if worker is not None and worker.isRunning():
        return
    window.set_export_busy(True, "正在检查云端导出服务…")
    worker = _ExportValidationWorker(window.validate_export_environment, window)
    window._scheme2_export_validation_worker = worker

    def proceed():
        window.set_export_busy(False, "")
        window._scheme2_export_validation_passed = True
        window.confirm_and_export()

    worker.succeeded.connect(proceed)
    worker.failed.connect(window.confirmation_failed)
    worker.finished.connect(lambda: setattr(window, "_scheme2_export_validation_worker", None))
    worker.finished.connect(worker.deleteLater)
    worker.start()


def _sync_export_company(window):
    """Copy the visible buyer without reusing an edited combo's stale code."""

    visible = getattr(window, "scheme2_company", None)
    export_combo = getattr(window, "company_combo", None)
    if not isinstance(visible, QComboBox) or not isinstance(export_combo, QComboBox):
        return
    text = visible.currentText().strip()
    data = visible.currentData()
    # Editable QComboBox keeps currentData() from its old selected row even
    # after the user types a different customer. Only a matching row label
    # can authorize reusing that code, and the export label must agree too.
    matches = [i for i in range(export_combo.count())
               if text and export_combo.itemText(i).strip() == text]
    index = -1
    if text and data is not None and visible.itemText(visible.currentIndex()).strip() == text:
        candidate = export_combo.findData(data)
        if candidate in matches:
            index = candidate
    if index < 0 and matches:
        index = matches[0]
    with QSignalBlocker(export_combo):
        if index >= 0:
            export_combo.setCurrentIndex(index)
        else:
            export_combo.setCurrentIndex(-1)
            if text and not export_combo.isEditable():
                export_combo.addItem(text)
                export_combo.setCurrentIndex(export_combo.count() - 1)
        if export_combo.isEditable():
            export_combo.setEditText(text)


class _Scheme2PageRecognitionWorker(QThread):
    succeeded = Signal(object, object)
    failed = Signal(object, str)

    def __init__(self, recognition_tools, page_entry, parent=None):
        super().__init__(parent)
        self.recognition_tools = recognition_tools
        self.page_entry = page_entry
        self.scan = page_entry.setdefault("_page_scan", PageScan())

    def run(self):
        entry = self.page_entry
        source = str(entry["source_path"])
        page_index = int(entry["page_index"])
        try:
            recognition_path = source
            with page_scan_scope(self.scan), tempfile.TemporaryDirectory(prefix="scheme2-recognition-") as folder:
                if Path(source).suffix.lower() == ".pdf":
                    reader = PdfReader(source)
                    try:
                        if not 0 <= page_index < len(reader.pages):
                            raise ValueError("图纸页码无效")
                        page = reader.pages[page_index]
                        try:
                            angle = pdf_view_rotation(page)
                        except Exception:  # Direction hints are optional for damaged PDF streams.
                            angle = None
                        if angle is not None:
                            self.scan.native_rotation = angle
                            self.scan.publish(angle)
                        writer = PdfWriter()
                        writer.add_page(page)
                        recognition_path = str(Path(folder) / f"page-{page_index + 1}.pdf")
                        with open(recognition_path, "wb") as stream:
                            writer.write(stream)
                        writer.close()
                    finally:
                        reader.close()
                item = self.recognition_tools.recognize_document(recognition_path)
            if not isinstance(item, dict):
                raise ValueError("图纸识别未返回有效结果")
            if item.get("error"):
                raise ValueError(str(item.get("message") or item["error"]))
            self._apply_source_context(item, entry)
            self.succeeded.emit(entry["key"], item)
        except Exception as error:
            self.failed.emit(entry["key"], str(error))

    @staticmethod
    def _apply_source_context(item, entry):
        source = str(entry["source_path"])
        page_index = int(entry["page_index"])
        page_count = int(entry["page_count"])
        for record in (item, *(item.get("cabinet_candidates") or [])):
            if not isinstance(record, dict):
                continue
            record["source_path"] = source
            record["path"] = source
            record["source_page_index"] = page_index
            record["source_page_number"] = page_index + 1
            record["source_page_count"] = page_count
            record.setdefault("candidate_id", entry["key"])


def _number(value, fallback=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return fallback
    return result


def _money(value):
    return f"{money(_number(value)):,.2f}"


def _surface_default_price(value):
    text = str(value or "").strip()
    for name, price in SURFACE_DEFAULT_PRICES.items():
        if text == name or name in text:
            return price
    return SURFACE_DEFAULT_PRICES["橘纹"]


def _formula(item):
    value = item.get("formula") if isinstance(item, dict) else None
    return value if isinstance(value, dict) else {}


def _quick(item):
    value = item.get("quick") if isinstance(item, dict) else None
    return value if isinstance(value, dict) else {}


def _attachment_amount(row):
    price = row.get("unit_price_override", row.get("matched_price", 0))
    sign = -1 if int(_number(row.get("attachment_price_sign", 1), 1)) == -1 else 1
    return _number(row.get("quantity", 1), 1) * abs(_number(price)) * sign


def _displayed_attachment_quantity(row):
    from attachment_v2_client import displayed_attachment_quantity
    return displayed_attachment_quantity(row)


def _attachment_total(item):
    return sum(_attachment_amount(row) for row in item.get("attachments", []) if isinstance(row, dict))


def _popup_quick_amount(row):
    """Return the quick amount currently visible in the attachment editor."""

    return quick_attachment_line_amount(row)


def _popup_formula_amount(row):
    """Return the formula cost currently visible in the attachment editor."""

    if row.get("pending_manual_dimensions"):
        return 0.0
    return money(_number(row.get("formula_amount"), 0.0))


def _quote_with_popup_attachment_fee(quote, attachments, amount_getter):
    """Replace a stale aggregate attachment fee with the popup row sum."""

    normalized = dict(quote or {})
    current_fee = money_sum(amount_getter(row) for row in attachments)
    stored_fee = _number(normalized.get("attachment_fee"), current_fee)
    normalized["attachment_fee"] = current_fee
    if normalized.get("total_cost") is not None:
        if normalized.get("base_price") is not None:
            normalized["total_cost"] = money_sum((_number(normalized.get("base_price")), current_fee))
        else:
            normalized["total_cost"] = money_sum((_number(normalized.get("total_cost")), -stored_fee, current_fee))
    return normalized, current_fee


def _remove_zero_quantity_installation_boards(item):
    from attachment_v2_client import is_zero_quantity_installation_board

    attachments = item.get("attachments") or []
    retained = [row for row in attachments if not is_zero_quantity_installation_board(row)]
    if len(retained) == len(attachments):
        return
    item["attachments"] = retained
    priced_rows = [row for row in retained if isinstance(row, dict)]
    for key, amount in (("formula", _popup_formula_amount), ("quick", _popup_quick_amount)):
        item[key], _ = _quote_with_popup_attachment_fee(item.get(key), priced_rows, amount)
    item.pop("cost_detail_rows", None)
    item.pop("quote_display", None)
    if item.get("attachment_contract") == 2:
        item["attachment_snapshot_dirty"] = True


def _cost_product(item):
    return str(
        item.get("scheme2_selected_product_name")
        or item.get("scheme2_selected_product_code")
        or item.get("product_code")
        or "—"
    )


def _material_difference_amount(item):
    """Undiscounted material/body-thickness weight surcharges, charged once per set."""
    thickness = thickness_surcharge_amount(item)

    material_code = str(item.get("material_code") or "").strip().upper()
    if material_code != "SUS316":
        return thickness
    state = item.get("scheme2_cost_settings")
    if not isinstance(state, dict):
        state = {}
    unit_price = max(
        0.0,
        _number(state.get("material_difference"), DEFAULT_MATERIAL_DIFFERENCE_UNIT_PRICE),
    )
    formula = _formula(item)
    total_weight = max(0.0, _number(formula.get("corrected_material_weight_kg")))
    material_rows = formula.get("material_details")
    if not isinstance(material_rows, list) or not material_rows:
        material_rows = formula.get("cabinet_material_part_details") or []
    sgcc_weight = sum(
        max(0.0, _number(row.get("billable_weight_kg")))
        for row in material_rows
        if isinstance(row, dict)
        and str(row.get("material_code") or "").strip().upper() == "SGCC"
    )
    return money_sum((thickness, money_product(max(0.0, total_weight - sgcc_weight), unit_price)))


def _self_made_weight(item):
    """Same full-precision per-set weight used by automatic freight."""
    return float(self_made_weight(item))


def _formula_with_manufacturing(item, formula):
    freight = max(0, _number(item.get('freight_fee', item.get('freight', 0))))
    if not has_manufacturing_cost(item) or missing_management_costs(formula):
        return apply_management_fee(formula, freight)
    from quick_discount_rules import quick_order_line_breakdown
    attachments = [row for row in item.get('attachments', []) if isinstance(row, dict)]
    quick, _ = _quote_with_popup_attachment_fee(_quick(item), attachments, _popup_quick_amount)
    line = quick_order_line_breakdown(quick, attachments, _number(item.get('quick_discount', 1), 1),
        max(1, int(_number(item.get('quantity', 1), 1))), _number(item.get('ganged_cabinet_count', 1), 1),
        quick_freight_fee(item), _material_difference_amount(item))
    result = manufacturing_cost_snapshot(formula, line['equivalent_unit_total'], freight)
    if has_tax_cost(item):
        try:
            result = with_tax_cost(result, attachments, line['equivalent_unit_total'], freight)
        except TaxCostError as error:
            result.update(tax_cost=None, tax_cost_basis=TAX_COST_BASIS, tax_cost_error=str(error), tax_cost_error_code=error.code, total_cost=None)
            result.pop('tax_cost_notice', None)
    return result


def _recalculate_item_management(item):
    formula, _ = _quote_with_popup_attachment_fee(
        _formula(item), [row for row in item.get("attachments", []) if isinstance(row, dict)],
        _popup_formula_amount,
    )
    updated = with_cost_allocation(_formula_with_manufacturing(item, formula),
        item.get('attachments') or [])
    if updated != _formula(item):
        current = _formula(item)
        current.update(updated)
        for key in ('cost_allocation', 'tax_cost_error', 'tax_cost_error_code', 'tax_cost_notice'):
            if key not in updated:
                current.pop(key, None)
        item["formula"] = current
        item.pop("cost_detail_rows", None)
    return updated


def _cost_price_components(item):
    from cost_price_breakdown import quick_price_components
    attachments = [row for row in item.get('attachments', []) if isinstance(row, dict)]
    quick, _ = _quote_with_popup_attachment_fee(_quick(item), attachments, _popup_quick_amount)
    return quick_price_components(quick, attachments, _number(item.get('quick_discount', 1), 1),
        quick_freight_fee(item), _material_difference_amount(item), thickness_surcharge_amount(item))


class QuickPriceBreakdownDialog(QDialog):
    """A read-only explanation, shared by own and received-version costs."""
    SIZE = QSize(680, 440)

    def __init__(self, window, title, components, bucket):
        super().__init__(window)
        from dialog_style import style_dialog, DIALOG_METRICS
        from quote_management import table
        self.setWindowTitle(title + '明细')
        self.setObjectName('scheme2QuickPriceBreakdownDialog')
        self.resize(self.SIZE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*([DIALOG_METRICS['content_inset']] * 4))
        note = QLabel('单台／单套金额 · ' + ('已按本版本折扣系数计算' if bucket == 'discounted' else '以下项目不参与折扣'))
        note.setWordWrap(True)
        layout.addWidget(note)
        grid = table(('项目名称', '原金额', '折扣系数', '折后金额' if bucket == 'discounted' else '金额'))
        grid.setObjectName('scheme2QuickPriceBreakdownTable')
        grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            grid.setColumnWidth(column, 115)
        group = components.get(bucket) if isinstance(components, dict) else None
        rows = group.get('rows', []) if isinstance(group, dict) else []
        price_items = {'柜体'} if bucket == 'discounted' else {'运费', '材料差价', '料厚差价'}
        display_rows = []
        missing_names = False
        for value in rows:
            if details := value.get('details'):
                display_rows.extend((detail['name'], detail, value['discount']) for detail in details)
            elif value['category'] in price_items:
                display_rows.append((value['category'], value, value['discount']))
            else:
                missing_names = True
        grid.setRowCount(len(display_rows) + 1)
        for row, (label, value, discount) in enumerate(display_rows):
            for column, text in enumerate((label, _money(value['original']),
                    f"{_number(discount):g}", _money(value['amount']))):
                cell = QTableWidgetItem(text)
                if column:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                else:
                    cell.setToolTip(label.strip())
                grid.setItem(row, column, cell)
        for column, text in enumerate(('汇总', '', '', _money(group['total']) if group else '未记录')):
            cell = QTableWidgetItem(text)
            font = cell.font(); font.setBold(True); cell.setFont(font)
            if column == 3:
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.setItem(len(display_rows), column, cell)
        if group is None:
            note.setText('该版本未保存此报价分项，请查看原报价。')
        elif missing_names:
            note.setText(note.text() + '。该版本部分附件未保存名称，相关金额已计入汇总。')
        layout.addWidget(grid, 1)
        close = QPushButton('关闭'); close.setObjectName('scheme2PrimaryGhost'); close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.table = grid
        style_dialog(self)
        grid.resizeRowsToContents()


def _show_quick_price_breakdown(window, item, column, *, components=None):
    if components is None and item is not None:
        saved = (item.get('quote_cost_display') or {}).get('price_breakdown')
        if _quote_remark_readonly(window) and saved:
            # Keep the frozen prices. An older own snapshot can show names
            # from its saved attachments if the matching category reconciles.
            components = deepcopy(saved)
            if item.get('attachments'):
                try:
                    candidates = _cost_price_components(item)
                except (ValueError, TypeError):
                    candidates = {}
                for group in ('fixed', 'discounted'):
                    details_by_category = {row['category']: row for row in candidates.get(group, {}).get('rows', [])}
                    for row in (components.get(group) or {}).get('rows', []):
                        current = details_by_category.get(row.get('category'), {})
                        if not row.get('details') and current.get('details') and all(
                            current.get(key) == row.get(key) for key in ('original', 'discount', 'amount')
                        ):
                            row['details'] = current['details']
        else:
            components = _cost_price_components(item)
    bucket = 'fixed' if column == FIXED_QUOTE_COLUMN else 'discounted'
    QuickPriceBreakdownDialog(window, HEADERS[column], components, bucket).exec()


def _item_production_total(item):
    formula = dict(_formula(item))
    allocation = formula.get('cost_allocation')
    if allocation and not allocation.get('complete'):
        return None
    formula['attachment_fee'] = money_sum(_popup_formula_amount(row) for row in item.get('attachments', []) if isinstance(row, dict))
    return production_total(_formula_with_manufacturing(item, formula), max(1, int(_number(item.get('quantity', 1), 1))))


def _item_gross_cost_total(item):
    production = _item_production_total(item)
    if production is None or item.get('gross_margin_basis') != GROSS_MARGIN_BASIS:
        return production
    freight = max(0, _number(item.get('freight_fee', item.get('freight', 0))))
    quantity = max(1, int(_number(item.get('quantity', 1), 1)))
    return money_sum((production, money_product(freight, quantity)))


def _row_values(item):
    formula = _formula(item)
    attachments = [row for row in item.get("attachments", []) if isinstance(row, dict)]
    quick, _ = _quote_with_popup_attachment_fee(
        _quick(item), attachments, _popup_quick_amount,
    )
    formula_current_fee = money_sum(_popup_formula_amount(row) for row in attachments)
    formula = dict(formula)
    formula["attachment_fee"] = formula_current_fee
    quantity = max(1, int(_number(item.get("quantity", 1), 1)))
    freight = max(0.0, _number(item.get("freight_fee", item.get("freight", 0))))
    formula = _formula_with_manufacturing(item, formula)
    formula_unit = money_sum((_number(formula.get("total_cost")), freight))
    discount = _number(item.get("quick_discount", 1), 1)
    material_difference = _material_difference_amount(item)
    quick_freight = quick_freight_fee(item)
    face_base = money_sum((_number(quick.get("total_cost")), quick_freight, material_difference))
    # The old Scheme2 summary applied the discount to the whole quick total:
    # ``(cabinet + attachments + freight) * discount``.  That bypassed the
    # shared selective-discount rules and incorrectly discounted items such
    # as 接地线/铜排 as well as freight.  Use the same line breakdown as the
    # cost page and exporter: eligible attachment categories are discounted,
    # original-price attachments and freight are added afterwards.
    try:
        from quick_discount_rules import quick_order_line_breakdown
    except ModuleNotFoundError:  # Package import used by focused tests.
        from .quick_discount_rules import quick_order_line_breakdown
    ganged_count = _number(item.get("ganged_cabinet_count"), 1)
    if ganged_count <= 1 and isinstance(item.get("ganged_cabinets"), list):
        ganged_count = max(1, len(item["ganged_cabinets"]))
    quick_line = quick_order_line_breakdown(
        quick,
        attachments,
        discount,
        quantity,
        ganged_count,
        quick_freight,
        material_difference,
    )
    quote = quick_line["equivalent_unit_total"]
    quote_total = quick_line["line_total"]
    from cost_price_breakdown import quick_price_components
    components = quick_price_components(quick, attachments, discount, quick_freight, material_difference, thickness_surcharge_amount(item))
    cost_total = money_product(formula_unit, quantity)
    gross_margin = profit_rate(quote_total, _item_gross_cost_total(item))
    net_margin = profit_rate(quote_total, cost_total) if formula.get('total_cost') is not None else None
    billable_weight = _self_made_weight(item)
    specification = str(item.get("specification") or item.get("model_code") or "—")
    name = str(item.get("name") or item.get("model_code") or "未命名")
    product = _cost_product(item)
    allocation=formula.get('cost_allocation') or {}
    cost_columns=allocation['totals'] if allocation.get('complete') else formula
    return (
        "", name, product, specification,
        _number(cost_columns.get("material_cost")),
        _number(cost_columns.get("auxiliary_cost")),
        _number(cost_columns.get("labor_cost")),
        _number(cost_columns.get("attachment_fee"), _attachment_total(item)),
        _number(cost_columns.get("spray_cost")),
        _number(formula.get("management_fee")),
        freight, quantity, f"{len(attachments)} 项 ›", face_base, discount,
        quote, quote_total, formula_unit, cost_total,
        profit_percentage(gross_margin), _money(billable_weight), "明细 ›",
        material_difference,
        money_sum(_popup_quick_amount(row) for row in attachments),
        components['fixed']['total'], components['discounted']['total'],
        profit_percentage(net_margin),
        formula.get('manufacturing_cost') if has_manufacturing_cost(item) else None,
        quick_freight,
        formula.get("tax_cost") if has_tax_cost(item) else None,
    )


def _replace_component(item, key, value):
    formula = _formula(item)
    old = _number(formula.get(key))
    formula[key] = round(max(0.0, value), 2)
    formula["total_cost"] = round(max(0.0, _number(formula.get("total_cost")) - old + formula[key]), 2)


def _material_price_caption(material_code):
    code = str(material_code or "").strip().upper()
    return {
        "SUS304": "SUS304价格",
        "SUS316": "SUS316价格",
        "SECC": "碳钢价格",
    }.get(code, "碳钢价格")


def _reprice_material_details(item, state):
    formula = _formula(item)
    children = formula.get("ganged_cabinet_costs") or []
    repriced_children = []
    if children:
        for child in children:
            if isinstance(child, dict) and isinstance(child.get("formula_cost"), dict):
                repriced_children.append(_reprice_material_details(
                    {"formula": child["formula_cost"], "material_code": item.get("material_code")}, state))
    groups = formula.get("material_details")
    if not isinstance(groups, list) or not groups:
        if repriced_children and all(repriced_children):
            _replace_component(item, "material_cost", sum(
                _number(child["formula_cost"].get("material_cost")) for child in children
                if isinstance(child, dict) and isinstance(child.get("formula_cost"), dict)))
            return True
        return False
    selected_code = str(item.get("material_code") or "").strip().upper()
    current_price = material_unit_price(state, selected_code)
    galvanized_price = _number(state.get("galvanized_price"))

    def price_for(code):
        normalized = str(code or "").strip().upper()
        if normalized in MATERIAL_PRICE_KEYS:
            return material_unit_price(state, normalized)
        if normalized in GALVANIZED_MATERIAL_CODES or (normalized == "SECC" and selected_code != "SECC"):
            return galvanized_price
        if normalized == selected_code:
            return current_price
        return None

    total = 0.0
    for group in groups:
        if not isinstance(group, dict):
            return False
        price = price_for(group.get("material_code"))
        if price is None:
            return False
        weight = _number(group.get("billable_weight_kg"))
        group["material_unit_price"] = price
        group["material_cost"] = round(weight * price, 2)
        total += weight * price
    for detail in formula.get("cabinet_material_part_details", []):
        if not isinstance(detail, dict):
            continue
        price = price_for(detail.get("material_code"))
        if price is None:
            continue
        detail["material_unit_price"] = price
        detail["material_cost"] = round(_number(detail.get("billable_weight_kg")) * price, 8)
    if len(groups) == 1:
        formula["material_unit_price"] = groups[0]["material_unit_price"]
    _replace_component(item, "material_cost", total)
    return True


def _repair_missing_material_prices(item, defaults=None):
    """Repair legacy/portable snapshots whose priced material rows became zero."""
    formula = _formula(item)
    details = [
        row for row in formula.get("cabinet_material_part_details", []) or []
        if isinstance(row, dict)
    ]
    if not any(
        _number(row.get("billable_weight_kg")) > 0
        and _number(row.get("material_unit_price")) <= 0
        for row in details
    ):
        return False

    material_code = str(item.get("material_code") or "").strip().upper()
    fallback = {
        "galvanized_price": 4.55,
        "carbon_price": 4.20,
        "stainless_price": STAINLESS_DEFAULT_PRICES.get(
            material_code, STAINLESS_DEFAULT_PRICES["SUS304"]
        ),
        "material_difference": DEFAULT_MATERIAL_DIFFERENCE_UNIT_PRICE,
        "waste_factor": 1.20,
        "labor_discount": 1.0,
        "surface_price": 26.0,
    }
    if isinstance(defaults, dict):
        fallback.update(defaults)
    for code, key in MATERIAL_PRICE_KEYS.items():
        fallback.setdefault(key, STAINLESS_DEFAULT_PRICES[code])
    existing = item.get("scheme2_cost_settings")
    if not isinstance(existing, dict):
        existing = {}
    state = migrate_material_prices(existing, material_code, fallback)
    for key in ("galvanized_price", "carbon_price", *MATERIAL_PRICE_KEYS.values()):
        if _number(state.get(key)) <= 0:
            state[key] = fallback[key]
    item["scheme2_cost_settings"] = state
    if not _reprice_material_details(item, state):
        return False
    item.pop("cost_detail_rows", None)
    return True


def _current_material_unit_price(item):
    formula = _formula(item)
    selected_code = str(item.get("material_code") or "").strip().upper()
    for group in formula.get("material_details") or []:
        if str(group.get("material_code") or "").strip().upper() == selected_code:
            return _number(group.get("material_unit_price"))
    return _number(formula.get("material_unit_price"))


def _selected_row(window):
    table = getattr(window, "summary_table", None)
    if not isinstance(table, QTableWidget):
        return -1
    rows = table.selectionModel().selectedRows()
    if rows:
        return rows[0].row()
    return table.currentRow()


def _selected_item(window):
    row = _selected_row(window)
    items = getattr(window, "draft_items", [])
    return items[row] if 0 <= row < len(items) else None


def _field(label, control):
    box = QFrame()
    box.setObjectName("scheme2Field")
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(3)
    text = QLabel(label)
    text.setObjectName("scheme2FieldLabel")
    layout.addWidget(text)
    layout.addWidget(control)
    return box


def _inline_field(label, control):
    box = QFrame()
    box.setObjectName("scheme2Field")
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    text = QLabel(label)
    text.setObjectName("scheme2FieldLabel")
    text.setBuddy(control)
    layout.addWidget(text)
    layout.addWidget(control, 1)
    return box


def _price_spin(value=0.0):
    control = QDoubleSpinBox()
    control.setRange(0, 999999.99)
    control.setDecimals(2)
    control.setSingleStep(.1)
    control.setValue(value)
    return control


def _sidebar_price_spin(value, display_decimals=2, decimals=2):
    control = _SchemePencilSpinBox(display_decimals)
    control.setRange(0, 999999.99)
    control.setDecimals(decimals)
    control.setSingleStep(.1)
    control.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    control.setFixedHeight(36)
    control.setValue(value)
    return control


class _DoubleClickEditGuard(QObject):
    """Arm a native monetary spin box only after a left-button double click."""

    def __init__(self, spin):
        super().__init__(spin)
        install_wheel_edit_guard()
        self.spin = spin
        self.line_edit = spin.lineEdit()
        self.armed = False
        self.line_edit.setReadOnly(True)
        self.spin.setProperty("schemeEditing", False)
        self.spin.installEventFilter(self)
        self.line_edit.installEventFilter(self)
        self.spin.editingFinished.connect(self._finish)

    def _begin(self):
        if not self.spin.isEnabled() or self.spin.property("schemeReadOnly"):
            return
        self.armed = True
        self.line_edit.setReadOnly(False)
        self._refresh_edit_frame(True)
        self.spin.setFocus(Qt.FocusReason.MouseFocusReason)
        self.line_edit.selectAll()

    def _refresh_edit_frame(self, editing):
        if self.spin.property("schemeReadOnly"):
            editing = False
            font = self.line_edit.font(); font.setUnderline(False); self.line_edit.setFont(font)
        self.spin.setProperty("schemeEditing", editing)
        if self.spin.property("schemeUnderlineIdle"):
            font = self.line_edit.font()
            font.setUnderline(not editing)
            self.line_edit.setFont(font)
        self.spin.style().unpolish(self.spin)
        self.spin.style().polish(self.spin)
        self.spin.update()

    def _finish(self):
        if not self.armed:
            return
        self.armed = False
        try:
            self.line_edit.setReadOnly(True)
            self._refresh_edit_frame(False)
        except RuntimeError:
            pass

    def eventFilter(self, watched, event):
        if watched is not self.spin and watched is not self.line_edit:
            return super().eventFilter(watched, event)
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonDblClick:
            if event.button() == Qt.MouseButton.LeftButton:
                self._begin()
                # Keep the whole amount selected instead of native word-only selection.
                return True
            return False
        if event_type == QEvent.Type.FocusOut and self.armed:
            self._finish()
        if event_type == QEvent.Type.KeyPress and not self.armed:
            if event.key() not in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Escape):
                event.ignore()
                return True
        return super().eventFilter(watched, event)


class _AttachmentUnitPriceSpin(QDoubleSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        # Retain sub-cent legacy units without filling every cell with zeros.
        decimal = self.locale().decimalPoint()
        if decimal in text:
            whole, fraction = text.rsplit(decimal, 1)
            return whole + decimal + fraction.rstrip("0").ljust(2, "0")
        return text


def _double_click_edit_spin(parent=None, spin_class=QDoubleSpinBox):
    spin = spin_class(parent)
    spin._double_click_edit_guard = _DoubleClickEditGuard(spin)
    return spin


class _SchemeDimensionEditor(QDialog):
    def __init__(self, parent, title, dimensions, current_values):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("scheme2DimensionDialog")
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if parent is not None:
            self.resize(parent.size())
            self.move(parent.mapToGlobal(QPoint(0, 0)))

        overlay = QVBoxLayout(self)
        overlay.setContentsMargins(0, 0, 0, 0)
        shell = QFrame()
        shell.setObjectName("scheme2DimensionShell")
        shell.setFixedWidth(362)
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 14)
        shell_layout.setSpacing(0)

        title_bar = QFrame()
        title_bar.setObjectName("scheme2DimensionTitleBar")
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(14, 0, 8, 0)
        title_label = QLabel(title)
        title_label.setObjectName("scheme2DimensionTitle")
        close_button = QToolButton()
        close_button.setObjectName("scheme2DimensionClose")
        close_button.setText("×")
        close_button.setFixedSize(28, 28)
        close_button.clicked.connect(self.reject)
        title_layout.addWidget(title_label)
        title_layout.addStretch(1)
        title_layout.addWidget(close_button)
        shell_layout.addWidget(title_bar)

        form = QFormLayout()
        form.setContentsMargins(16, 16, 16, 8)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        self.fields = {}
        for name in dimensions:
            field = QLineEdit(str(current_values.get(name) or ""))
            field.setObjectName("scheme2DimensionInput")
            field.setPlaceholderText("请输入正数（mm）")
            validator = QDoubleValidator(0.0, 999999.0, 3, field)
            validator.setNotation(QDoubleValidator.Notation.StandardNotation)
            field.setValidator(validator)
            self.fields[name] = field
            form.addRow(str(name), field)
        shell_layout.addLayout(form)

        hint = QLabel("仅接受正数，单位固定 mm；非法输入时确定按钮置灰")
        hint.setObjectName("scheme2DimensionHint")
        shell_layout.addWidget(hint)
        actions = QHBoxLayout()
        actions.setContentsMargins(16, 12, 16, 0)
        actions.setSpacing(10)
        actions.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("scheme2DimensionCancel")
        confirm = QPushButton("确定")
        confirm.setObjectName("scheme2DimensionConfirm")
        for button in (cancel, confirm):
            button.setMinimumSize(62, 34)
            button.setAutoDefault(False)
            button.setDefault(False)
        cancel.clicked.connect(self.reject)
        confirm.clicked.connect(self.accept)
        actions.addWidget(cancel)
        actions.addWidget(confirm)
        shell_layout.addLayout(actions)

        overlay.addStretch(1)
        overlay.addWidget(shell, 0, Qt.AlignmentFlag.AlignCenter)
        overlay.addStretch(1)
        self.confirm_button = confirm
        for field in self.fields.values():
            field.textChanged.connect(self._refresh_validity)
        self._refresh_validity()

    def _refresh_validity(self):
        try:
            valid = bool(self.fields) and all(float(field.text().strip()) > 0 for field in self.fields.values())
        except ValueError:
            valid = False
        self.confirm_button.setEnabled(valid)

    def values(self):
        return {name: float(field.text().strip()) for name, field in self.fields.items()}


def _attachment_dimension_or_model(source):
    """Show only attachment catalogue dimensions, never cabinet target size."""
    item_name = str(source.get("item_name") or "").strip()
    if item_name in LIGHT_SWITCH_OPTIONS:
        return item_name
    if str(source.get("category_level1") or "").strip() == "照明灯/行程开关":
        return str(source.get("specification") or source.get("model_code") or item_name).strip()
    manual = source.get("manual_inputs") or {}
    if "玻璃门" in str(source.get("item_name") or ""):
        width, height = (_number(manual.get(key)) for key in ("玻璃门宽度", "玻璃门高度"))
        if width > 0 and height > 0:
            return f"宽 {width:g} × 高 {height:g} mm"
    if "分段板" in str(source.get("item_name") or ""):
        width = _number(source.get("size_match_target_width_mm") or source.get("width_mm"))
        height = _number(manual.get("分段板高度"))
        if width > 0 and height > 0:
            return f"宽 {width:g} × 高 {height:g} mm"
    matched_size = size_match_display_text(source)
    if matched_size not in (None, "通用"):
        return matched_size
    dimensions = []
    for axis, label in (("width", "宽"), ("depth", "深"), ("height", "高")):
        number = _number(source.get(f"{axis}_mm"))
        if number > 0:
            dimensions.append((axis, label, number))
    if len(dimensions) == 3:
        by_axis = {axis: value for axis, _label, value in dimensions}
        return f"{by_axis['width']:g}×{by_axis['depth']:g}×{by_axis['height']:g} mm"
    if dimensions:
        return " × ".join(f"{label} {value:g}" for _axis, label, value in dimensions) + " mm"

    return str(source.get("model_code") or "").strip()


def _ganged_attachment_number(source):
    raw = source.get("ganged_cabinet_index", source.get("ganged_fixed_base_index"))
    try:
        return int(raw) + 1 if raw is not None and int(raw) >= 0 else None
    except (TypeError, ValueError):
        return None


def _attachment_popup_cost_editable(source):
    return source.get("custom") is True or (
        _ganged_attachment_number(source) is not None
        and size_match_attachment_name(source) in {
            "固定底座", "活动底座", "安装板", "JK安装板", "防雨顶",
            "分段板", "内门", "玻璃门", "通风顶罩",
        }
    )


def _attachment_popup_text(source):
    """One display identity for the cost popup and default quotation remarks."""
    name = str(source.get("item_name") or source.get("name") or ("自定义附件" if not source else "附件"))
    cabinet_number = _ganged_attachment_number(source)
    if cabinet_number is not None:
        name = re.sub(r"^柜体\s*\d+\s*[｜:：]\s*", "", name)
        name = f"柜体{cabinet_number}｜{name}"
    is_light_switch = (str(source.get("category_level1") or "").strip() == "照明灯/行程开关"
                       or name == "照明灯/行程开关" or name in LIGHT_SWITCH_OPTIONS)
    if is_light_switch:
        name = "照明灯/行程开关"
    spec = _attachment_dimension_or_model(source)
    if name in ATTACHMENT_MODEL_OPTIONS and not source.get("custom"):
        spec = str(source.get("model_code") or source.get("specification") or "").strip()
    return name, spec, is_light_switch


def _attachment_popup_quantity(source):
    """Use the selected-attachments editor's single-cabinet/set count."""
    from attachment_v2_client import allows_negative_attachment_quantity
    lower = -9999 if allows_negative_attachment_quantity(source) else 1
    return max(lower, min(9999, round(_displayed_attachment_quantity(source))))


class AttachmentEditor(QDialog):
    DEFAULT_SIZE = QSize(990, 315)
    MINIMUM_SIZE = QSize(640, 240)
    HEADERS = ("名称", "尺寸 / 规格", "数量", "成本单价", "成本总价", "单价", "面价", "折扣单价", "折扣总价")
    ROW_HEIGHT = 42
    COL_NAME = 0
    COL_SPECIFICATION = 1
    COL_QUANTITY = 2
    COL_UNIT_COST = 3
    COL_FORMULA_AMOUNT = 4
    COL_UNIT_AMOUNT = 5
    COL_AMOUNT = 6
    COL_DISCOUNTED_UNIT = 7
    COL_DISCOUNTED_AMOUNT = 8

    def __init__(self, window, item, *, include_cabinet=True):
        super().__init__(window)
        self.window = window
        self.item = item
        self._cabinet_cell = None
        self.discount_factor = _number(item.get("quick_discount"), 1)
        _quote_item_remark(item, preserve_existing=_preserve_quote_remark(window))
        from attachment_v2_client import confirmation_inputs
        self.original_snapshot_inputs = confirmation_inputs(item.get("attachments", []))
        self._catalogue_preview = None
        # A row is already a complete cabinet/ganged set; the product's order
        # quantity must never change these editable attachment values.
        self.cabinet_quantity = 1
        self.setWindowTitle("已选附件")
        self.setObjectName("scheme2AttachmentEditorDialog")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # Keep this editor independent from the main-window proportional style
        # scaling.  Otherwise inherited enlarged fonts overflow the fixed table
        # columns after maximizing the main window.
        self.setStyleSheet("""
            QDialog#scheme2AttachmentEditorDialog { background:transparent; font-size:12px; }
            QFrame#scheme2AttachmentEditorShell { background:#FFFFFF; border:1px solid #B8BEC7; border-radius:14px; }
            QFrame#scheme2AttachmentEditorHeader { background:#F6F7F9; border:0; border-bottom:1px solid #D7DCE3; min-height:40px; max-height:40px; }
            QLabel#scheme2AttachmentEditorTitle { color:#1F3A6A; font-size:13px; font-weight:600; border:0; }
            QToolButton#scheme2AttachmentEditorClose { color:#8A8A86; background:transparent; border:0; font-size:18px; }
            QToolButton#scheme2AttachmentEditorClose:hover { color:#C62828; }
            QTableWidget#scheme2AttachmentEditorTable { background:#FFFFFF; border:0; gridline-color:transparent; outline:0; font-size:12px; color:#2A3541; }
            QTableWidget#scheme2AttachmentEditorTable::item { padding:6px 8px; border:0; border-bottom:1px solid #D7DCE3; }
            QTableWidget#scheme2AttachmentEditorTable QHeaderView::section { background:#2563EB; color:#FFFFFF; border:0; padding:7px 8px; font-size:12px; font-weight:600; }
            QSpinBox#scheme2AttachmentEditorQuantity, QDoubleSpinBox#scheme2AttachmentEditorCost, QDoubleSpinBox#scheme2AttachmentEditorAmount, QComboBox#scheme2AttachmentModelCombo { font-size:12px; min-height:24px; max-height:30px; }
            QDoubleSpinBox#scheme2AttachmentEditorCost[schemeEditing="false"],
            QDoubleSpinBox#scheme2AttachmentEditorAmount[schemeEditing="false"] {
                background:transparent; border:0; border-radius:0; padding:2px 8px;
            }
            QDoubleSpinBox#scheme2AttachmentEditorCost[schemeEditing="true"],
            QDoubleSpinBox#scheme2AttachmentEditorAmount[schemeEditing="true"] {
                background:#FFFFFF; border:2px solid #2563EB; border-radius:6px; padding:0;
            }
        """)
        self.setMinimumSize(self.MINIMUM_SIZE)
        self.resize(self.DEFAULT_SIZE)
        self.setSizeGripEnabled(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        shell = QFrame()
        shell.setObjectName("scheme2AttachmentEditorShell")
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 10)
        layout.setSpacing(0)
        outer.addWidget(shell)
        header = _SchemeAttachmentHeader(self)
        header.setObjectName("scheme2AttachmentEditorHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(13, 0, 8, 0)
        title = QLabel("已选附件")
        title.setObjectName("scheme2AttachmentEditorTitle")
        close_button = QToolButton()
        close_button.setObjectName("scheme2AttachmentEditorClose")
        close_button.setCursor(Qt.CursorShape.ArrowCursor)
        close_button.setText("×")
        close_button.setToolTip("保存并关闭")
        close_button.setFixedSize(28, 28)
        close_button.clicked.connect(self.accept)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        self.catalogue_button = QPushButton("从附件库添加")
        self.catalogue_button.setObjectName("scheme2PrimaryGhost")
        self.catalogue_button.setVisible(not is_standalone(item))
        self.catalogue_button.setEnabled(
            not _quote_remark_readonly(window) and not _received_cost_view(window)
            and item.get("attachment_contract") == 2 and bool(item.get("quote_line_id"))
        )
        if not self.catalogue_button.isEnabled():
            self.catalogue_button.setToolTip("可编辑的柜体报价需有计算快照。旧报价请先重新计算。")
        self.catalogue_button.clicked.connect(self._add_catalogue_attachment)
        header_layout.addWidget(self.catalogue_button)
        self.dimensions_button = QToolButton()
        self.dimensions_button.setObjectName("scheme2AttachmentDimensions")
        self.dimensions_button.setText("修改尺寸…")
        self.dimensions_button.setToolTip("选择有孔承板或无孔承板，修改高度、宽度并重新计算成本")
        self.dimensions_button.setEnabled(False)
        self.dimensions_button.hide()
        self.dimensions_button.clicked.connect(self._edit_support_plate_dimensions)
        header_layout.addWidget(self.dimensions_button)
        header_layout.addWidget(close_button)
        layout.addWidget(header)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setObjectName("scheme2AttachmentEditorTable")
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.horizontalHeaderItem(self.COL_DISCOUNTED_UNIT).setToolTip(
            f"参与折扣的项目按当前系数 {self.discount_factor:g} 计算，不参与折扣的附件按原价（系数 1）。")
        self.table.horizontalHeaderItem(self.COL_DISCOUNTED_AMOUNT).setToolTip(
            "折扣总价 = 数量 × 折扣单价。折扣单价按单价乘折扣系数，四舍五入到分。")
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.setToolTip("可修改数量和单价；折扣单价与折扣总价自动计算。逐柜尺寸附件和人工新增附件的成本单价可双击修改。右键可新增临时附件或删除所选。")
        self.table.customContextMenuRequested.connect(self._show_table_menu)
        table_header = self.table.horizontalHeader()
        table_header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(self.COL_SPECIFICATION, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(self.COL_QUANTITY, QHeaderView.ResizeMode.Fixed)
        for column in (self.COL_UNIT_COST, self.COL_FORMULA_AMOUNT, self.COL_UNIT_AMOUNT,
                       self.COL_DISCOUNTED_UNIT, self.COL_DISCOUNTED_AMOUNT):
            table_header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, 112)
        self.table.setColumnWidth(self.COL_QUANTITY, 62)
        self.table.showColumn(self.COL_UNIT_AMOUNT)
        self.table.hideColumn(self.COL_AMOUNT)
        self.table.cellClicked.connect(self.edit_missing_dimensions)
        self.table.cellDoubleClicked.connect(self._begin_model_edit)
        self.table.itemSelectionChanged.connect(self._update_dimension_action)
        layout.addWidget(self.table, 1)
        for attachment in item.get("attachments", []):
            if isinstance(attachment, dict):
                self.add_row(attachment, refresh_discounted_amounts=False)
        if include_cabinet and not is_standalone(item):
            self._add_cabinet_row()
        self._refresh_discounted_amounts()
        self._update_dimension_action()

    def attachment_row_count(self):
        return self.table.rowCount() - (self._cabinet_cell is not None)

    def _add_cabinet_row(self):
        formula = _formula(self.item)
        parts = [_number(formula.get(key), float("nan")) for key in COST_PARTS]
        cost = _money(money_sum(parts)) if all(math.isfinite(value) for value in parts) else "—"
        quick = _quick(self.item)
        attachments = [row for row in self.item.get("attachments", []) if isinstance(row, dict)]
        face = (quick_discount_breakdown(quick, attachments, self.discount_factor)["base_price"]
                if quick.get("base_price") is not None or quick.get("total_cost") is not None else None)
        face_text = _money(face) if face is not None else "—"
        discounted = _money(money_product(face, self.discount_factor)) if face is not None else "—"
        specification = self.item.get("specification") or self.item.get("model_code") or "—"
        # Display the cabinet first while keeping attachment indices aligned with the draft.
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setRowHeight(row, self.ROW_HEIGHT)
        self.table.verticalHeader().moveSection(row, 0)
        for column, value in enumerate(("柜体", str(specification), "1", cost, cost, face_text, face_text, discounted, discounted)):
            cell = QTableWidgetItem(value)
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            cell.setBackground(QColor("#F0F6FD"))
            font = cell.font()
            font.setBold(True)
            cell.setFont(font)
            if column >= self.COL_QUANTITY:
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if column in (self.COL_UNIT_COST, self.COL_FORMULA_AMOUNT):
                cell.setToolTip("单台／单套柜体的材料、辅材、人工和喷涂成本合计。")
            self.table.setItem(row, column, cell)
        self._cabinet_cell = self.table.item(row, self.COL_NAME)

    def _update_dimension_action(self):
        from support_plate_pricing import is_support_plate
        row = self.table.currentRow()
        cell = self.table.item(row, self.COL_NAME) if row >= 0 else None
        source = cell.data(ROLE_ROW) if cell is not None else None
        self.dimensions_button.setVisible(any(
            is_support_plate(self.table.item(index, self.COL_NAME).data(ROLE_ROW) or {})
            for index in range(self.attachment_row_count())
            if self.table.item(index, self.COL_NAME) is not None))
        self.dimensions_button.setEnabled(
            isinstance(source, dict) and is_support_plate(source)
            and row not in getattr(self, "_pending_reprices", {}))

    def _edit_support_plate_dimensions(self):
        if self.dimensions_button.isEnabled():
            self.edit_missing_dimensions(self.table.currentRow(), self.COL_SPECIFICATION, force=True)

    def _show_table_menu(self, position):
        if is_standalone(self.item):
            return  # Independent entries are added/deleted in the cost table.
        if getattr(self, "_pending_reprices", {}) or self._catalogue_preview is not None:
            return
        menu = QMenu(self)
        add_action = menu.addAction("＋ 临时附件")
        remove_action = menu.addAction("删除所选")
        remove_action.setEnabled(0 <= self.table.currentRow() < self.attachment_row_count())
        chosen = menu.exec(self.table.viewport().mapToGlobal(position))
        if chosen is add_action:
            self.add_row()
        elif chosen is remove_action and 0 <= self.table.currentRow() < self.attachment_row_count():
            self.table.removeRow(self.table.currentRow())
            self._refresh_discounted_amounts()

    def _add_catalogue_attachment(self):
        from shiboken6 import isValid
        from attachment_v2_client import prepare_draft_catalog_attachment
        from quote_scheme_center import _run

        if (not self.catalogue_button.isEnabled() or self._catalogue_preview is not None
                or getattr(self, "_pending_reprices", {})):
            return
        picker = _CostAttachmentCatalogue(self)
        catalog, version = [], None

        def loaded(body):
            nonlocal catalog, version
            if not isValid(picker) or not picker.isVisible():
                return
            version = body.get("data_version") if isinstance(body, dict) else None
            items = body.get("items") if version else None
            if not isinstance(items, list):
                failed("附件目录返回无效，请重试。")
                return
            catalog = [row for row in items if isinstance(row, dict) and row.get("attachment_price_id")
                       and row.get("item_name") and row.get("is_active") is not False]
            picker.set_catalogue(catalog)

        def failed(message):
            if isValid(picker) and picker.isVisible():
                picker.status.setText(f"读取附件库失败：{message}")
                picker.retry.show()

        def load():
            picker.retry.hide()
            picker.status.setText("正在读取附件库…")
            try:
                _run(self.window, "GET", "/api/attachments/catalog?v=2", None, loaded, failed)
            except RuntimeError as error:
                failed(str(error))

        picker.retry.clicked.connect(load)
        QTimer.singleShot(0, picker, load)
        result = picker.exec()
        if not isValid(picker):
            return
        choice = picker.selected_attachment()
        picker.deleteLater()
        if result != QDialog.DialogCode.Accepted or choice is None:
            return
        try:
            additions = prepare_draft_catalog_attachment(self.item, choice, catalog, version)
        except ValueError as error:
            QMessageBox.warning(self, "附件匹配失败", str(error))
            return
        existing = set()
        for row in range(self.attachment_row_count()):
            source = self.table.item(row, self.COL_NAME).data(ROLE_ROW) or {}
            existing.add((str(source.get("attachment_price_id")), _ganged_attachment_number(source)))
        additions = [source for source in additions
                     if (str(source.get("attachment_price_id")), _ganged_attachment_number(source)) not in existing]
        if not additions:
            QMessageBox.information(self, "已选附件", "这项附件已在清单中，可直接修改数量。")
            return
        self._preview_catalogue_additions(additions)

    def _preview_catalogue_additions(self, additions):
        from shiboken6 import isValid

        token = object()
        self._catalogue_preview = token
        self.catalogue_button.setEnabled(False)
        self.catalogue_button.setText("正在计算附件…")
        calculated = []

        def current():
            return isValid(self) and self._catalogue_preview is token

        def finished():
            self._catalogue_preview = None
            self.catalogue_button.setEnabled(True)
            self.catalogue_button.setText("从附件库添加")

        def failed(message):
            if current():
                finished()
                QMessageBox.warning(self, "附件计算失败", str(message))

        def next_attachment():
            if len(calculated) == len(additions):
                first = self.attachment_row_count()
                for source in calculated:
                    self.add_row(source, refresh_discounted_amounts=False)
                self._refresh_discounted_amounts()
                self.table.selectRow(first)
                self._update_dimension_action()
                finished()
                return
            try:
                self.window.recalculate_draft_attachment(
                    self.item, additions[len(calculated)], succeeded, failed, allow_pending_manual=True
                )
            except (AttributeError, ValueError, RuntimeError) as error:
                failed(str(error))

        def succeeded(row):
            if current():
                calculated.append(row)
                next_attachment()

        next_attachment()

    def reject(self):
        self._catalogue_preview = None
        super().reject()

    def add_row(self, attachment=None, *, refresh_discounted_amounts=True):
        source = attachment if isinstance(attachment, dict) else {
            "custom": True, "item_name": "自定义附件", "category_level1": "其他附件", "quantity": 1}
        from attachment_v2_client import is_base_attachment, default_base_attachment, discard_automatic_amount_override, quote_item_base_height
        source = discard_automatic_amount_override(source)
        if is_base_attachment(source) and not is_standalone(self.item):
            source = default_base_attachment(source, quote_item_base_height(self.item, source))
        row = self.attachment_row_count()
        self.table.insertRow(row)
        if self._cabinet_cell is not None:
            header = self.table.verticalHeader()
            header.moveSection(header.visualIndex(self._cabinet_cell.row()), 0)
        self.table.setRowHeight(row, self.ROW_HEIGHT)
        name, spec, is_light_switch = _attachment_popup_text(source)
        self.table.setItem(row, self.COL_NAME, QTableWidgetItem(name))
        specification_item = QTableWidgetItem(spec)
        if is_standalone(self.item):
            specification_item.setFlags(specification_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        specification_item.setData(ROLE_DERIVED_SPEC, spec)
        if is_light_switch or (name in ATTACHMENT_MODEL_OPTIONS and not source.get("custom")):
            specification_item.setFlags(specification_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        if is_light_switch:
            specification_item.setFlags(specification_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self.table.setItem(row, self.COL_SPECIFICATION, specification_item)
        quantity = QSpinBox()
        quantity.setObjectName("scheme2AttachmentEditorQuantity")
        from attachment_v2_client import allows_negative_attachment_quantity
        negative_allowed = allows_negative_attachment_quantity(source)
        quantity.setRange(-9999 * self.cabinet_quantity if negative_allowed else 1,
                          9999 * self.cabinet_quantity)
        quantity.setSingleStep(self.cabinet_quantity)
        quantity.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        quantity.setAlignment(Qt.AlignmentFlag.AlignCenter)
        total_quantity = _attachment_popup_quantity(source) * self.cabinet_quantity
        quantity.setValue(total_quantity)
        if is_standalone(self.item):
            quantity.setValue(1)
            quantity.setReadOnly(True)
        quantity.setProperty("previousQuantity", quantity.value())
        quantity.setToolTip(
            "单台柜子／单套并柜所需附件数量；不随主表产品数量变化\n"
            "仅安装板允许负数量（负数表示扣减，0 表示保存时移除）；其他附件数量必须为正数"
        )
        self.table.setCellWidget(row, self.COL_QUANTITY, quantity)
        self.table.item(row, self.COL_NAME).setData(ROLE_ROW, dict(source))
        self._render_amounts(row, source)
        if refresh_discounted_amounts:
            self._refresh_discounted_amounts()
        quantity.valueChanged.connect(lambda value, widget=quantity:
            self._quantity_changed(self._widget_row(widget, self.COL_QUANTITY), value))

    def _widget_row(self, widget, column):
        return next((row for row in range(self.table.rowCount())
                     if self.table.cellWidget(row, column) is widget), -1)

    def _begin_model_edit(self, row, column):
        if column != self.COL_SPECIFICATION or not 0 <= row < self.attachment_row_count():
            return
        if is_standalone(self.item):
            from standalone_attachment_ui import edit_parameters
            edit_parameters(self, row)
            return
        source_item = self.table.item(row, self.COL_NAME)
        source = source_item.data(ROLE_ROW) if source_item is not None else None
        if not isinstance(source, dict) or source.get("custom"):
            return
        name = str(source.get("item_name") or "").strip()
        options = ATTACHMENT_MODEL_OPTIONS.get(name)
        if name in SUPPORT_PLATE_MODELS:
            # Include later catalogue additions without changing this UI code.
            options = tuple(dict.fromkeys((*options, *(
                str(item.get("model_code") or "").strip()
                for item in getattr(self.window, "_attachment_catalog_cache", [])
                if isinstance(item, dict) and item.get("category_level1") == "控制柜附件"
                and item.get("item_name") == name and str(item.get("model_code") or "").strip()
            ))))
        if not options or row in getattr(self, "_pending_reprices", {}):
            return
        existing = self.table.cellWidget(row, column)
        if isinstance(existing, QComboBox):
            existing.setFocus(Qt.FocusReason.MouseFocusReason)
            return
        selector = QComboBox()
        selector.setObjectName("scheme2AttachmentModelCombo")
        selector.view().setObjectName("scheme2AttachmentModelDropdown")
        selector.addItem("未选择", "")
        for option in options:
            selector.addItem(option, option)
        model = str(source.get("model_code") or source.get("specification") or "").strip()
        selector.setCurrentIndex(max(0, selector.findData(model)))
        self.table.setCellWidget(row, column, selector)
        selector.installEventFilter(self)
        selector.currentIndexChanged.connect(
            lambda _index, target_row=row, combo=selector:
                self._attachment_option_changed(target_row, combo.currentData())
        )
        selector.setFocus(Qt.FocusReason.MouseFocusReason)

    def _end_model_edit(self, row, selector=None):
        if row in getattr(self, "_pending_reprices", {}):
            return
        current = self.table.cellWidget(row, self.COL_SPECIFICATION)
        if not isinstance(current, QComboBox) or (selector is not None and current is not selector):
            return
        self.table.removeCellWidget(row, self.COL_SPECIFICATION)
        source_item = self.table.item(row, self.COL_NAME)
        specification = self.table.item(row, self.COL_SPECIFICATION)
        if source_item is not None and specification is not None:
            source = source_item.data(ROLE_ROW) or {}
            displayed = str(source.get("model_code") or source.get("specification") or "").strip()
            specification.setText(displayed)
            specification.setData(ROLE_DERIVED_SPEC, displayed)

    def _end_model_edit_if_idle(self, row, selector):
        if self.table.cellWidget(row, self.COL_SPECIFICATION) is selector:
            if not selector.view().isVisible():
                self._end_model_edit(row, selector)

    def eventFilter(self, watched, event):
        if isinstance(watched, QComboBox) and watched.objectName() == "scheme2AttachmentModelCombo":
            if event.type() == QEvent.Type.FocusOut:
                for row in range(self.table.rowCount()):
                    if self.table.cellWidget(row, self.COL_SPECIFICATION) is watched:
                        QTimer.singleShot(
                            0, lambda target_row=row, selector=watched:
                                self._end_model_edit_if_idle(target_row, selector)
                        )
                        break
            elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                for row in range(self.table.rowCount()):
                    if self.table.cellWidget(row, self.COL_SPECIFICATION) is watched:
                        QTimer.singleShot(0, lambda target_row=row, selector=watched:
                                          self._end_model_edit(target_row, selector))
                        break
        return super().eventFilter(watched, event)

    def _attachment_option_changed(self, row, model, is_light_switch=False):
        model = str(model or "").strip()
        if not model:
            self._end_model_edit(row)
            return
        source_item = self.table.item(row, self.COL_NAME)
        source = dict(source_item.data(ROLE_ROW) or {}) if source_item is not None else {}
        current = source.get("item_name") if is_light_switch else source.get("model_code")
        if str(current or "").strip() == model:
            self._end_model_edit(row)
            return
        from support_plate_pricing import is_support_plate, prepare_model_change
        support_plate = is_support_plate(source)
        if support_plate:
            source = prepare_model_change(source, self.item, getattr(self.window, "scheme2_defaults", {}))
        if is_light_switch:
            source.update({"category_level1": "照明灯/行程开关", "item_name": model, "specification": model})
            source.pop("model_code", None)
            source.pop("matched_specification", None)
        else:
            source.update({"model_code": model.upper(), "specification": model.upper(), "matched_specification": model.upper()})
            if source.get("item_name") == "三排安装梁":
                source["beam_model_manually_selected"] = True
            if source.get("item_name") == "电脑托盘":
                source["computer_tray_auto_match"] = False
                source.pop("quick_amount_override", None)
                source["custom_amount_edited"] = False
        reset_fields = ["attachment_price_id", "unit_price_override", "matched_price", "quick_amount"]
        if not support_plate:
            reset_fields.extend(("formula_amount", "formula_unit_cost_override", "formula_cost_edited"))
        for key in reset_fields:
            source.pop(key, None)
        source.pop("quick_amount_override", None)
        source["custom_amount_edited"] = False
        source_item.setData(ROLE_ROW, source)
        self._reprice_row(row, source)

    @staticmethod
    def _pending_dimensions(source):
        return [str(name) for name in source.get("pending_manual_dimensions", []) if str(name).strip()]

    @staticmethod
    def _display_amounts(source):
        from attachment_v2_client import discard_automatic_amount_override, manual_attachment_amount_edited
        source = discard_automatic_amount_override(source)
        pending = bool(AttachmentEditor._pending_dimensions(source))
        cost = 0.0 if pending else _number(source.get("formula_amount"), 0)
        fallback = cost * 1.2 if source.get("custom") else _attachment_amount(source)
        amount = 0.0 if pending else _number(source.get("quick_amount"), fallback)
        if not pending and manual_attachment_amount_edited(source):
            amount = _number(source.get("quick_amount_override"), amount)
        return cost, amount

    def _render_amounts(self, row, source):
        pending = bool(self._pending_dimensions(source))
        formula_amount, quick_amount = self._display_amounts(source)
        quantity = self.table.cellWidget(row, self.COL_QUANTITY).value()
        from attachment_v2_client import manual_attachment_amount_edited
        for column, total, object_name, changed, edited in (
            (self.COL_UNIT_COST, formula_amount, "scheme2AttachmentEditorCost",
             self._cost_changed, bool(source.get("formula_cost_edited") or source.get("custom_cost_edited"))),
            (self.COL_UNIT_AMOUNT, quick_amount, "scheme2AttachmentEditorAmount",
             self._amount_changed, manual_attachment_amount_edited(source)),
        ):
            editor = self.table.cellWidget(row, column)
            if not isinstance(editor, QDoubleSpinBox):
                editor = _double_click_edit_spin(spin_class=_AttachmentUnitPriceSpin)
                editor.setObjectName(object_name)
                if column == self.COL_UNIT_AMOUNT:
                    editor.setAccessibleName("单价")
                editor.setDecimals(6)
                editor.setRange(0, 999999.99)
                editor.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
                editor.setAlignment(Qt.AlignmentFlag.AlignRight)
                self.table.setCellWidget(row, column, editor)
                # Look up the row at edit time: removing a temporary attachment
                # must not leave callbacks pointing at an old row number.
                editor.valueChanged.connect(lambda value, widget=editor, target_column=column, handler=changed:
                    handler(self._widget_row(widget, target_column), value))
            unit = abs(total / quantity) if quantity else 0
            if column == self.COL_UNIT_COST and source.get("formula_unit_cost_override") is not None:
                unit = abs(_number(source["formula_unit_cost_override"]))
            elif column == self.COL_UNIT_COST and source.get("formula_unit_cost") is not None:
                saved_unit = abs(_number(source["formula_unit_cost"]))
                if money_product(saved_unit, abs(quantity)) == money(abs(total)):
                    unit = saved_unit
            if column == self.COL_UNIT_AMOUNT and edited and source.get("unit_price_override") is not None:
                saved_unit = abs(_number(source["unit_price_override"]))
                # Legacy adjustments could leave an older unit override next
                # to the actual edited line amount. Opening must keep that
                # saved amount; retain precise units only when consistent.
                if money_product(saved_unit, quantity) == money(total):
                    unit = saved_unit
            readonly_cost = column == self.COL_UNIT_COST and not _attachment_popup_cost_editable(source)
            editor.setProperty("schemeReadOnly", readonly_cost)
            editor.setReadOnly(readonly_cost)
            if readonly_cost:
                editor._double_click_edit_guard.armed = False
                editor.lineEdit().setReadOnly(True)
                editor.setProperty("schemeUnitCost", 0 if pending else unit)
            elif not editor._double_click_edit_guard.armed:
                editor.lineEdit().setReadOnly(True)
            with QSignalBlocker(editor):
                editor.setValue(0 if pending else unit)
            editor.setProperty("schemeEdited", edited)
            editor.setProperty("schemeUnderlineIdle", not readonly_cost)
            editor.setProperty("pending", pending)
            editor.setEnabled(not pending)
            editor.setToolTip("尺寸不完整，当前按 0 元计；点击“尺寸 / 规格”补充" if pending else
                              "目录成本单价只读，随目录及配置重新计算" if readonly_cost else
                              "左键双击修改单价；合计 = 单价 × 附件数量")
            editor._double_click_edit_guard._refresh_edit_frame(bool(editor.property("schemeEditing")))
        self._update_totals(row, pending=pending)
        specification = self.table.item(row, self.COL_SPECIFICATION)
        if pending and specification is not None:
            specification.setText("点击补充：" + "、".join(self._pending_dimensions(source)))
            specification.setData(Qt.ItemDataRole.ForegroundRole, QColor("#C62828"))
            for column in (self.COL_NAME, self.COL_SPECIFICATION, self.COL_QUANTITY):
                cell = self.table.item(row, column)
                if cell is not None:
                    cell.setBackground(QColor("#FAEEDA"))
        elif not pending:
            if specification is not None:
                specification.setText(_attachment_dimension_or_model(source))
                specification.setData(ROLE_DERIVED_SPEC, specification.text())
                specification.setData(Qt.ItemDataRole.ForegroundRole, None)
            for column in (self.COL_NAME, self.COL_SPECIFICATION, self.COL_QUANTITY):
                cell = self.table.item(row, column)
                if cell is not None:
                    cell.setData(Qt.ItemDataRole.BackgroundRole, None)

    def _discount_for_attachment(self, source):
        return self.discount_factor if quick_discount_category(source) else 1

    def _update_totals(self, row, *, pending=False):
        quantity = self.table.cellWidget(row, self.COL_QUANTITY).value()
        for unit_column, total_column in ((self.COL_UNIT_COST, self.COL_FORMULA_AMOUNT),
                                           (self.COL_UNIT_AMOUNT, self.COL_AMOUNT)):
            editor = self.table.cellWidget(row, unit_column)
            if editor is None:
                continue
            amount = money_product(editor.value(), quantity)
            cell = QTableWidgetItem(_money(amount))
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if pending:
                cell.setData(Qt.ItemDataRole.ForegroundRole, QColor("#C62828"))
                cell.setToolTip("尺寸不完整，当前按 0 元计；点击“尺寸 / 规格”补充")
            self.table.setItem(row, total_column, cell)

    def _refresh_discounted_amounts(self):
        from attachment_v2_client import is_zero_quantity_installation_board
        from cost_price_breakdown import quick_price_allocation

        rows = range(self.attachment_row_count())
        if not rows:
            return
        attachments = [self._store_prices(row, dict(self.table.item(row, self.COL_NAME).data(ROLE_ROW) or {}))
                       for row in rows]
        priced_rows = {row: source for row, source in enumerate(attachments)
                       if not is_zero_quantity_installation_board(source)}
        saved_attachments = [row for row in self.item.get("attachments", []) if isinstance(row, dict)]
        quick, _ = _quote_with_popup_attachment_fee(_quick(self.item), saved_attachments, _popup_quick_amount)
        _, totals = quick_price_allocation(quick, priced_rows.values(), self.discount_factor)
        totals_by_row = dict(zip(priced_rows, totals))
        calculating_rows = getattr(self, "_pending_reprices", {})
        for row, source in enumerate(attachments):
            self._update_discounted_amount(row, source, totals_by_row.get(row, 0), calculating=row in calculating_rows)

    def _update_discounted_amount(self, row, source, total, *, calculating=False):
        editor = self.table.cellWidget(row, self.COL_UNIT_AMOUNT)
        factor = self._discount_for_attachment(source)
        available = not (calculating or self._pending_dimensions(source) or source.get("status") == "ERROR")
        unit_text = total_text = "计算中…" if calculating else "—"
        if available:
            unit_text = _money(money_product(editor.value(), factor))
            total_text = _money(total)
        for column, text in ((self.COL_DISCOUNTED_UNIT, unit_text), (self.COL_DISCOUNTED_AMOUNT, total_text)):
            cell = QTableWidgetItem(text)
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if available and column == self.COL_DISCOUNTED_UNIT:
                cell.setToolTip(f"单价 {_money(editor.value())} 元 × 折扣系数 {factor:g}，自动计算。")
            self.table.setItem(row, column, cell)

    def _store_prices(self, row, data):
        from attachment_v2_client import normalize_installation_board_quantity
        from quick_discount_rules import ATTACHMENT_DISCOUNT_BASIS
        quantity = self.table.cellWidget(row, self.COL_QUANTITY).value()
        data["quantity"] = quantity
        data["attachment_price_sign"] = 1
        data = normalize_installation_board_quantity(data)
        cost = self.table.cellWidget(row, self.COL_UNIT_COST)
        face = self.table.cellWidget(row, self.COL_UNIT_AMOUNT)
        data["formula_amount"] = money_product(cost.value(), quantity)
        data["quick_amount"] = money_product(face.value(), quantity)
        data["quick_discount_basis"] = ATTACHMENT_DISCOUNT_BASIS
        if _attachment_popup_cost_editable(data) and cost.property("schemeEdited"):
            data["formula_cost_edited"] = True
            data["formula_unit_cost_override"] = cost.value()
        data["custom_amount_edited"] = bool(face.property("schemeEdited"))
        if face.property("schemeEdited") or data.get("custom"):
            data["unit_price_override"] = face.value()
            data["quick_amount_override"] = data["quick_amount"]
        else:
            data.pop("quick_amount_override", None)
        if data.get("custom"):
            data["custom_cost"] = data["formula_amount"]
            data["custom_cost_edited"] = bool(cost.property("schemeEdited"))
            data["matched_price"] = face.value()
        return data

    def _save_visible_prices(self, row):
        cell = self.table.item(row, self.COL_NAME)
        source = self._store_prices(row, dict(cell.data(ROLE_ROW) or {}))
        cell.setData(ROLE_ROW, source)
        self._update_totals(row, pending=bool(self._pending_dimensions(source)))
        self._refresh_discounted_amounts()

    def _amount_changed(self, row, value):
        if row < 0:
            return
        self.table.cellWidget(row, self.COL_UNIT_AMOUNT).setProperty("schemeEdited", True)
        self._save_visible_prices(row)

    def _cost_changed(self, row, value):
        if row < 0:
            return
        source = self.table.item(row, self.COL_NAME).data(ROLE_ROW) or {}
        cost = self.table.cellWidget(row, self.COL_UNIT_COST)
        if not _attachment_popup_cost_editable(source):
            with QSignalBlocker(cost):
                cost.setValue(cost.property("schemeUnitCost") or 0)
            return
        cost.setProperty("schemeEdited", True)
        face = self.table.cellWidget(row, self.COL_UNIT_AMOUNT)
        if source.get("custom") and not face.property("schemeEdited"):
            with QSignalBlocker(face):
                face.setValue(money_product(value, 1.2))
        self._save_visible_prices(row)

    def _quantity_changed(self, row, value):
        if row < 0:
            return
        cell = self.table.item(row, self.COL_NAME)
        source = dict(cell.data(ROLE_ROW) or {})
        source["cost_quantity_manual"] = True
        cell.setData(ROLE_ROW, source)
        self._save_visible_prices(row)

    def edit_missing_dimensions(self, row, column, *, force=False):
        if column != self.COL_SPECIFICATION or not 0 <= row < self.attachment_row_count():
            return
        if is_standalone(self.item):
            from standalone_attachment_ui import edit_parameters
            edit_parameters(self, row)
            return
        source_item = self.table.item(row, self.COL_NAME)
        source = dict(source_item.data(ROLE_ROW) or {}) if source_item is not None else {}
        missing = self._pending_dimensions(source)
        if force:
            from support_plate_pricing import is_support_plate
            if not is_support_plate(source) or row in getattr(self, "_pending_reprices", {}):
                return
            missing = ["孔承板高度", "孔承板宽度"]
        if not missing:
            return
        manual = source.get("manual_inputs") if isinstance(source.get("manual_inputs"), dict) else {}
        editor = _SchemeDimensionEditor(
            self,
            f"{source.get('item_name', '附件')} · 补充尺寸",
            missing,
            manual,
        )
        if editor.exec() != QDialog.DialogCode.Accepted:
            return
        values = editor.values()
        source["manual_inputs"] = {**manual, **values}
        source_item.setData(ROLE_ROW, source)
        specification = self.table.item(row, self.COL_SPECIFICATION)
        if specification is not None:
            dimension_text = "；".join(f"{name}={value:g} mm" for name, value in values.items())
            if source.get("item_name") in SUPPORT_PLATE_MODELS:
                # Formula dimensions are not a catalogue model. Keep the model
                # cell stable so closing the editor cannot save them as a code.
                specification.setToolTip(dimension_text)
            else:
                specification.setText(dimension_text)
            specification.setData(Qt.ItemDataRole.ForegroundRole, QColor("#B45309"))
        self._reprice_row(row, source, specification)

    def _reprice_row(self, row, source, specification=None):
        source_item = self.table.item(row, self.COL_NAME)
        source = dict(source)
        quantity_editor = self.table.cellWidget(row, self.COL_QUANTITY)
        if quantity_editor is not None:
            from attachment_v2_client import is_zero_quantity_installation_board, normalize_installation_board_quantity
            source["quantity"] = quantity_editor.value()
            source["attachment_price_sign"] = 1
            source = normalize_installation_board_quantity(source)
            source_item.setData(ROLE_ROW, source)
            if is_zero_quantity_installation_board(source):
                return
        pending = getattr(self, "_pending_reprices", {})
        token = object()
        pending[row] = token
        self._pending_reprices = pending
        self._update_dimension_action()
        if quantity_editor is not None:
            quantity_editor.setEnabled(False)
        specification_editor = self.table.cellWidget(row, self.COL_SPECIFICATION)
        if isinstance(specification_editor, QComboBox):
            specification_editor.setEnabled(False)
        amount_editor = self.table.cellWidget(row, self.COL_UNIT_AMOUNT)
        if isinstance(amount_editor, QDoubleSpinBox):
            amount_editor.setEnabled(False)
            amount_editor.setToolTip("计算中…")
        cost_editor = self.table.cellWidget(row, self.COL_UNIT_COST)
        if cost_editor is not None:
            cost_editor.setEnabled(False)
        formula_item = self.table.item(row, self.COL_FORMULA_AMOUNT)
        if formula_item is not None:
            formula_item.setText("计算中…")
            formula_item.setData(Qt.ItemDataRole.ForegroundRole, QColor("#B45309"))
        self._refresh_discounted_amounts()
        reprice = getattr(self.window, "recalculate_draft_attachment", None)
        def current():
            from shiboken6 import isValid
            return (isValid(self) and self.result() != QDialog.DialogCode.Accepted
                    and pending.get(row) is token and isValid(source_item)
                    and self.table.item(row, self.COL_NAME) is source_item)

        def finished():
            pending.pop(row, None)
            self._update_dimension_action()
            for editor in (quantity_editor, amount_editor, cost_editor, specification_editor):
                if editor is not None:
                    editor.setEnabled(True)

        def succeeded(calculated):
            if not current():
                return
            finished()
            source_item.setData(ROLE_ROW, dict(calculated))
            if isinstance(specification, QTableWidgetItem):
                specification.setData(Qt.ItemDataRole.ForegroundRole, QColor("#1C1C1E"))
            if isinstance(amount_editor, QDoubleSpinBox):
                amount_editor.setEnabled(True)
            if isinstance(specification_editor, QComboBox):
                specification_editor.setEnabled(True)
            self._render_amounts(row, calculated)
            self._refresh_discounted_amounts()
            if isinstance(specification_editor, QComboBox):
                QTimer.singleShot(0, lambda editor=specification_editor: self._end_model_edit(row, editor))

        def failed(message):
            if not current():
                return
            finished()
            source_item.setData(ROLE_ROW, {**source, "status": "ERROR", "error": str(message)})
            cost_editor.setEnabled(False)
            if isinstance(amount_editor, QDoubleSpinBox):
                with QSignalBlocker(amount_editor):
                    amount_editor.setValue(0)
                amount_editor.setEnabled(False)
                amount_editor.setProperty("pending", True)
            if isinstance(specification_editor, QComboBox):
                specification_editor.setEnabled(True)
            formula_item = self.table.item(row, self.COL_FORMULA_AMOUNT)
            if formula_item is not None:
                formula_item.setText(_money(0))
                formula_item.setData(Qt.ItemDataRole.ForegroundRole, QColor("#C62828"))
            self._refresh_discounted_amounts()
            if isinstance(specification_editor, QComboBox):
                QTimer.singleShot(0, lambda editor=specification_editor: self._end_model_edit(row, editor))
            QMessageBox.warning(self, "附件计算失败", str(message))

        if not callable(reprice):
            failed("附件数据库计算功能不可用。")
            return
        try:
            reprice(self.item, source, succeeded, failed)
        except Exception as error:
            failed(str(error))

    def accept(self):
        if getattr(self, "_pending_reprices", {}) or self._catalogue_preview is not None:
            QMessageBox.warning(self, "附件正在计算", "请等待附件计算完成后再确认。")
            return
        from attachment_v2_client import confirmation_inputs, is_zero_quantity_installation_board

        old_formula_total = _number(_formula(self.item).get("attachment_fee"), 0)
        old_quick_total = _number(_quick(self.item).get("attachment_fee"), _attachment_total(self.item))
        rows = []
        for row in range(self.attachment_row_count()):
            for column in (self.COL_QUANTITY, self.COL_UNIT_AMOUNT, self.COL_UNIT_COST):
                editor = self.table.cellWidget(row, column)
                if isinstance(editor, QAbstractSpinBox):
                    editor.interpretText()
            data = self.table.item(row, self.COL_NAME).data(ROLE_ROW) or {}
            data = dict(data)
            data["item_name"] = self.table.item(row, self.COL_NAME).text().strip() or "自定义附件"
            if _ganged_attachment_number(data) is not None:
                data["item_name"] = re.sub(r"^柜体\s*\d+\s*[｜:：]\s*", "", data["item_name"])
            if data.get('copied_attachment_name'):
                data['copied_attachment_name'] = data['item_name']
            specification_editor = self.table.cellWidget(row, self.COL_SPECIFICATION)
            specification_item = self.table.item(row, self.COL_SPECIFICATION)
            specification = (
                str(specification_editor.currentData() or "").strip()
                if isinstance(specification_editor, QComboBox)
                else specification_item.text().strip()
            )
            if isinstance(specification_editor, QComboBox) or (
                specification_item.data(ROLE_DERIVED_SPEC) != specification
            ):
                data["specification"] = specification
            if data.get("category_level1") == "照明灯/行程开关" and specification:
                data["item_name"] = specification
                data.pop("model_code", None)
            elif data.get("item_name") in ATTACHMENT_MODEL_OPTIONS and specification and not data.get("custom"):
                data["model_code"] = specification
            elif data.get("item_name") == "电脑托盘" and not data.get("custom") and not specification:
                data.pop("model_code", None)
                data.pop("specification", None)
                data["computer_tray_auto_match"] = True
            data = self._store_prices(row, data)
            if is_zero_quantity_installation_board(data):
                continue
            if not data.get("attachment_price_id") and not data.get("selection_source"):
                data["selection_source"] = "QUOTE_LOCAL"
            rows.append(data)
        self.item["attachments"] = rows
        if is_standalone(self.item):
            if len(rows) != 1:
                QMessageBox.warning(self, '独立附件', '每行仅保留一个独立附件，请在成本表新增其他附件。')
                return
            update_standalone_item(self.item, rows[0])
            self.window.refresh_summary()
            super().accept()
            return
        _quote_item_remark(self.item, preserve_existing=_preserve_quote_remark(self.window))
        self.item.pop("cost_detail_rows", None)
        self.item.pop("quote_display", None)
        self.item["pricing_basis"] = PRICING_BASIS
        if self.item.get("attachment_contract") == 2 and confirmation_inputs(rows) != self.original_snapshot_inputs:
            self.item["attachment_snapshot_dirty"] = True
        new_quick_total = money_sum(_popup_quick_amount(row) for row in rows)
        new_formula_total = money_sum(_popup_formula_amount(row) for row in rows)
        for quote, previous, current in (
            (_formula(self.item), old_formula_total, new_formula_total),
            (_quick(self.item), old_quick_total, new_quick_total),
        ):
            quote["attachment_fee"] = money(current)
            quote["total_cost"] = money_sum((_number(quote.get("total_cost")), -previous, current))
        self.window.refresh_summary()
        super().accept()


class _CostAttachmentCatalogue(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        from dialog_style import DIALOG_METRICS, style_dialog

        self.setWindowTitle("从附件库添加")
        self.resize(parent.minimumWidth(), parent.height())
        layout = QVBoxLayout(self)
        layout.setSpacing(DIALOG_METRICS["spacing"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索附件名称、型号或分类")
        self.search.setAccessibleName("搜索附件")
        self.search.setClearButtonEnabled(True)
        self.search.setEnabled(False)
        layout.addWidget(self.search)
        self.status = QLabel("正在读取附件库…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.retry = QPushButton("重试")
        self.retry.setAutoDefault(False)
        self.retry.hide()
        layout.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        self.list = QListWidget()
        self.list.setAccessibleName("数据库附件")
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("添加")
        self.confirm.setEnabled(False)
        self.confirm.setAutoDefault(False)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setText("取消")
        cancel.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.list.itemSelectionChanged.connect(lambda: self.confirm.setEnabled(self.selected_attachment() is not None))
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        self.search.textChanged.connect(self.filter_catalogue)
        layout.addWidget(buttons)
        style_dialog(self)

    def set_catalogue(self, catalog):
        self.list.clear()
        grouped = {}
        for row in catalog:
            group = tuple(str(row.get(key) or "").strip() for key in
                          ("category_level1", "category_level2", "category_level3", "item_name"))
            label = " / ".join(dict.fromkeys(part for part in group if part))
            sized = size_match_attachment_name(row)
            model = str(row.get("model_code") or "").strip()
            if sized:
                entry = grouped.get(group)
                if entry is not None:
                    entry.setData(ROLE_DERIVED_SPEC, entry.data(ROLE_DERIVED_SPEC) + " " + model)
                    continue
                label += " · 按柜体尺寸匹配"
            else:
                label = " · ".join(dict.fromkeys(part for part in (label, model, _attachment_dimension_or_model(row)) if part))
            entry = QListWidgetItem(label, self.list)
            entry.setData(ROLE_ROW, row)
            entry.setData(ROLE_DERIVED_SPEC, label + " " + model)
            if sized:
                grouped[group] = entry
        self.search.setEnabled(True)
        self.search.setFocus()
        self.filter_catalogue(self.search.text())

    def filter_catalogue(self, text):
        tokens = unicodedata.normalize("NFKC", text).casefold().split()
        visible = 0
        for index in range(self.list.count()):
            entry = self.list.item(index)
            terms = unicodedata.normalize("NFKC", entry.data(ROLE_DERIVED_SPEC)).casefold()
            matches = all(token in terms for token in tokens)
            if not matches and entry.isSelected():
                entry.setSelected(False)
            entry.setHidden(not matches)
            visible += int(matches)
        self.status.setText(f"{visible} 项可选" if visible else "没有匹配的附件。")

    def selected_attachment(self):
        selected = self.list.selectedItems()
        return selected[0].data(ROLE_ROW) if selected else None

    def accept(self):
        if self.selected_attachment() is not None:
            super().accept()


def _attachment_summary_identity(source):
    catalogue_id = source.get("attachment_price_id")
    name = str(source.get("item_name") or source.get("name") or "附件")
    return (str(catalogue_id) if catalogue_id is not None else (name, source.get("unit")),
            _attachment_dimension_or_model(source), bool(source.get("custom")),
            bool(AttachmentEditor._pending_dimensions(source)),
            json.dumps(source.get("manual_inputs") or {}, sort_keys=True, ensure_ascii=False))


def _apply_attachment_summary_price(items, identity, unit_price, members=None):
    # Capture every old amount before changing anything, including rows that
    # may share a legacy attachment object. Quantity/cost/snapshot stay intact.
    plans = []
    for item in items:
        sources = [source for source in item.get("attachments", []) if isinstance(source, dict)]
        matches = [(source, AttachmentEditor._display_amounts(source)[1]) for source in sources
                   if _attachment_summary_identity(source) == identity
                   and (members is None or any(owner is item and row is source for owner, row in members))]
        if matches:
            old_fee = _number(_quick(item).get("attachment_fee"), sum(
                AttachmentEditor._display_amounts(source)[1] for source in sources))
            plans.append((item, matches, old_fee))
    for item, matches, old_fee in plans:
        delta = 0.0
        for source, old_amount in matches:
            amount = money_product(unit_price, _displayed_attachment_quantity(source))
            source["unit_price_override"] = money(abs(unit_price))
            source["quick_amount_override"] = source["quick_amount"] = amount
            source["custom_amount_edited"] = True
            delta += amount - old_amount
        quote = _quick(item)
        item["pricing_basis"] = PRICING_BASIS
        quote["attachment_fee"] = money_sum((old_fee, delta))
        if quote.get("total_cost") is not None:
            quote["total_cost"] = money_sum((_number(quote["total_cost"]), delta))


def _all_attachment_rows(items):
    """Project the same per-cabinet values shown by AttachmentEditor, then sum."""
    grouped = {}
    for item in items:
        cabinets = max(1, int(_number(item.get("quantity", 1), 1)))
        for source in item.get("attachments", []):
            if not isinstance(source, dict):
                continue
            name = _attachment_summary_name(source)
            spec = _attachment_dimension_or_model(source)
            selected = _displayed_attachment_quantity(source)
            pending = bool(AttachmentEditor._pending_dimensions(source))
            cost, amount = AttachmentEditor._display_amounts(source)
            identity = _attachment_summary_identity(source)
            # Different dimensions, materials, catalogue choices or unit costs
            # remain separate. Ganged bases already have independent child rows:
            # multiplying them by the child count again would double-count.
            key = (identity, name, item.get("material_code"), cost / selected if selected else cost)
            row = grouped.setdefault(key, dict(name=name, specification=spec, quantity=0.0,
                                               cost=0.0, amount=0.0, identity=identity, pending=pending, members=[]))
            row["members"].append((item, source))
            row["quantity"] += selected * cabinets
            row["cost"] = money_sum((row["cost"], money_product(cost, cabinets)))
            row["amount"] = money_sum((row["amount"], money_product(amount, cabinets)))
    rows = list(grouped.values())
    for row in rows:
        row["unit_price"] = money(row["amount"] / row["quantity"]) if row["quantity"] else 0.0
    return rows


def _attachment_summary_name(source):
    name = str(source.get("item_name") or source.get("name") or "附件").strip()
    return re.sub(r"^柜体\s*\d+\s*[｜:：]\s*", "", name)


def _attachment_summary_named_amounts(item):
    amounts = {}
    for source in item.get("attachments", []):
        if isinstance(source, dict):
            name = _attachment_summary_name(source)
            amounts[name] = amounts.get(name, 0.0) + AttachmentEditor._display_amounts(source)[1]
    return amounts


def _attachment_summary_columns(items):
    names = dict.fromkeys(("固定底座", "木托"))
    selected_names = set()
    material_difference = attachment_difference = False
    for item in items:
        amounts = _attachment_summary_named_amounts(item)
        selected_names.update(amounts)
        names.update(dict.fromkeys(amounts))
        listed = sum(amounts.values())
        fee = _number(_quick(item).get("attachment_fee"), listed)
        # Stale aggregate fees are not a separate, chargeable attachment.
        material_difference |= str(item.get("material_code") or "").strip().upper() == "SUS316" or bool(_formula(item).get("thickness_comparison"))
    return tuple(name for name in names if name in selected_names), material_difference, attachment_difference


def _attachment_summary_matched_size(item):
    """Read the price lookup snapshot, never infer a match from input dimensions."""
    def dimensions(match):
        if not isinstance(match, dict):
            return "—"
        parts = []
        for key in ("reference_width_mm", "reference_depth_mm", "reference_height_mm"):
            try:
                value = Decimal(str(match.get(key)))
            except (ValueError, TypeError, ArithmeticError):
                return "—"
            if not value.is_finite() or value <= 0:
                return "—"
            text = format(value, "f")
            parts.append(text.rstrip("0").rstrip(".") if "." in text else text)
        return "*".join(parts)

    matched = _quick(item).get("matched_experience")
    if not isinstance(matched, dict):
        return "—"
    children = matched.get("items")
    if isinstance(children, list) and children:
        return "\n".join(f"柜体{index}：{dimensions(child)}"
                         for index, child in enumerate(children, 1))
    return dimensions(matched)


def _attachment_summary_product_values(item, sequence, columns=None):
    """Show the cabinet's original price alongside unchanged quote totals."""
    from cost_price_breakdown import quick_price_allocation

    values = _row_values(item)
    names, show_material, show_difference = columns or _attachment_summary_columns([item])
    amounts = _attachment_summary_named_amounts(item)
    listed = sum(amounts.values())
    quick = _quick(item)
    fee = _number(quick.get("attachment_fee"), listed)
    discount = values[14]
    sources = [source for source in item.get("attachments", []) if isinstance(source, dict)]
    components, totals = quick_price_allocation(quick, sources, discount)
    discounted_amounts = {}
    for source, total in zip(sources, totals):
        name = _attachment_summary_name(source)
        discounted_amounts[name] = money_sum((discounted_amounts.get(name, 0), total))
    attachments = tuple(discounted_amounts.get(name, 0.0) for name in names)
    residual = fee - listed
    freight = quick_freight_fee(item)
    # One cabinet/set, before discount; never derive it as the residual of
    # discounted attachment columns. The shared helper also recovers legacy
    # snapshots without base_price from total_cost minus the stored fee.
    cabinet = components["discounted"]["rows"][0]["original"]
    extra = ((values[22],) if show_material else ()) + (
        (residual,) if show_difference else ())
    return (sequence, values[1], values[3], values[11], "台", values[15], values[16],
            values[13], values[13] * values[11], _attachment_summary_matched_size(item),
            cabinet, *attachments, *extra, freight, discount)


def _manual_matched_size_rows(item):
    matched = _quick(item).get("matched_experience")
    matched = matched if isinstance(matched, dict) else {}
    count = max(1, int(_number(item.get("ganged_cabinet_count"), 1)))
    children = matched.get("items") if count > 1 else [matched]
    if not isinstance(children, list) or len(children) != count:
        children = [{} for _ in range(count)]
    rows = []
    for child in children:
        child = child if isinstance(child, dict) else {}
        parts = [child.get(key) for key in ("reference_width_mm", "reference_depth_mm", "reference_height_mm")]
        rows.append("*".join(str(part) for part in parts) if all(part is not None for part in parts) else "")
    return rows


def _parse_manual_matched_size(text):
    parts = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[*×xX]\s*(\d+(?:\.\d+)?)\s*[*×xX]\s*(\d+(?:\.\d+)?)\s*", text)
    if not parts:
        raise ValueError("请按宽*深*高填写尺寸，例如 800*600*2000（mm）。")
    values = [float(value) for value in parts.groups()]
    if any(not math.isfinite(value) or value <= 0 or value > 1e6 for value in values):
        raise ValueError("匹配尺寸必须为有效正数。")
    return dict(zip(("width_mm", "depth_mm", "height_mm"), values))


def _manual_match_snapshot_request(item):
    """Recover a missing cabinet snapshot from this order, never live controls.

    Popup attachments are deliberately not repriced/reinserted. Document-time
    hydration will combine them with the new server-calculated cabinet costs.
    """
    defaults = {key: value for key, _label, value, _decimals in COEFFICIENT_FIELDS}
    defaults["surface_price"] = _surface_default_price(item.get("coating_type"))
    settings = migrate_material_prices(item.get("scheme2_cost_settings"), item.get("material_code"), defaults)
    prefix = "MATCH_" + uuid4().hex
    formula = item.get("formula_base") or _formula(item)
    payload = {key: deepcopy(item[key]) for key in (
        "product_code", "model_code", "material_code", "width_mm", "height_mm", "depth_mm",
        "coating_type", "variant_code", "single_door_count", "double_door_count",
    ) if item.get(key) is not None}
    for key in ("width_mm", "height_mm", "depth_mm"):
        if not math.isfinite(_number(payload.get(key), float("nan"))) or _number(payload.get(key)) <= 0:
            raise ValueError("原订单实际尺寸不完整，请先编辑并重新计算整柜。")
    if not payload.get("product_code") or not payload.get("material_code"):
        raise ValueError("原订单产品或材质不完整，请先编辑并重新计算整柜。")
    payload.update(
        quote_id=prefix, quote_date=item.get("quote_date") or date.today().isoformat(),
        attachments=[], attachment_contract=2, pricing_basis=PRICING_BASIS,
        cabinet_body_thickness_mm=item.get("cabinet_body_thickness_mm", 1.5),
        waste_factor=item.get("waste_factor", settings.get("waste_factor", 1.2)),
        galvanized_sheet_unit_price_override=settings["galvanized_price"],
        carbon_steel_unit_price_override=settings["carbon_price"],
        material_unit_price_override=material_unit_price(settings, item.get("material_code")),
        surface_treatment_unit_price_override=settings.get("surface_price", _surface_default_price(item.get("coating_type"))),
        base_material_weight_kg=formula.get("corrected_material_weight_kg"),
        product_area_m2=formula.get("product_area_m2"),
    )
    payload["coating_type"] = payload.get("coating_type") or "橘纹"
    # Old rows can predate explicit door fields. Keep the saved product variant.
    payload.setdefault("single_door_count", 0 if "DOUBLE" in str(item.get("product_code")) else 1)
    payload.setdefault("double_door_count", 1 if "DOUBLE" in str(item.get("product_code")) else 0)
    children = deepcopy(item.get("ganged_cabinets") or [])
    count = int(_number(item.get("ganged_cabinet_count"), len(children) or 1))
    if count <= 1 and not children:
        return "/api/quotes/calculate-dual", payload, payload
    if count < 2 or count != len(children):
        raise ValueError("原订单子柜尺寸不完整，请先编辑并重新计算整柜。")
    costs = formula.get("ganged_cabinet_costs") or []
    cabinets = []
    for index, child in enumerate(children):
        local = costs[index].get("formula_cost", {}) if index < len(costs) else {}
        cabinet = {**payload, **child, "quote_id": f"{prefix}-{index+1}",
                   "base_material_weight_kg": local.get("corrected_material_weight_kg"),
                   "product_area_m2": local.get("product_area_m2")}
        cabinet.pop("attachment_contract", None)  # Child quotes are rolled back by the batch service.
        cabinets.append(cabinet)
    payload.update(quote_id=cabinets[0]["quote_id"], ganged_cabinet_count=count,
                   ganged_cabinets=children, ganged_cabinet_inputs=cabinets)
    return "/api/quotes/calculate-ganged", {"cabinets": cabinets, "attachment_total": 0,
                                            "attachment_payload": payload}, payload


def _apply_manual_quick_match(window, item, result, source_line_id, sizes, recovered=None):
    if getattr(window, "_quote_scheme_read_only", False):
        raise ValueError("当前方案只读，请先建立修订方案后再修改匹配尺寸。")
    if getattr(window, "_scheme2_document_busy", False):
        raise ValueError("报价单任务正在进行，本次取价结果未应用，请完成后重试。")
    original_id = recovered["original_line_id"] if recovered else source_line_id
    if not any(current is item for current in window.draft_items) or item.get("quote_line_id") != original_id:
        raise ValueError("原订单已变化，本次取价结果未应用，请重新打开附件汇总。")
    if not isinstance(result, dict) or result.get("attachment_contract") != 2 or result.get("source_quote_line_id", "").lower() != source_line_id.lower():
        raise ValueError("取价响应与当前订单不一致，原报价未修改。")
    line_id = result.get("quote_line_id")
    if not isinstance(line_id, str) or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", line_id) or line_id.lower() == source_line_id.lower():
        raise ValueError("新的柜体取价快照未保存，原报价未修改。")
    quick = result.get("quick_quote")
    if not isinstance(quick, dict):
        raise ValueError("柜体取价结果不完整。")
    price = _number(quick.get("base_price"), float("nan"))
    if not math.isfinite(price) or price < 0:
        raise ValueError("数据库未返回有效柜体价格，原报价未修改。")
    matched = quick.get("matched_experience")
    matches = matched.get("items") if isinstance(matched, dict) and len(sizes) > 1 else [matched]
    if not isinstance(matches, list) or len(matches) != len(sizes) or any(
        not isinstance(match, dict) or any(_number(match.get("reference_" + key), -1) != size[key]
                                         for key in ("width_mm", "depth_mm", "height_mm"))
        for match, size in zip(matches, sizes)
    ):
        raise ValueError("数据库返回的匹配尺寸与人工指定尺寸不一致，原报价未修改。")
    fee = money_sum(_attachment_summary_named_amounts(item).values())
    updated = {**_quick(item), **deepcopy(quick), "attachment_fee": fee,
               "total_cost": money_sum((price, fee))}
    previous = dict(item)
    try:
        if recovered:
            base = deepcopy(recovered["result"]["formula_cost"])
            formula = {**base, "labor_cost": money_product(base["labor_cost"], item.get("labor_multiplier", 1))}
            item.update(formula_base=base, formula=formula, quote_date=recovered["environment"]["quote_date"])
            for key in ("coating_type", "cabinet_body_thickness_mm", "waste_factor"):
                if item.get(key) is None:
                    item[key] = recovered["environment"][key]
            item.pop("cost_detail_rows", None)
            item.pop("scheme2_cost_bases", None)
            _recalculate_item_management(item)
        item.update(quick=updated, quote_line_id=line_id, attachment_contract=2, pricing_basis=PRICING_BASIS)
        item.pop("quote_display", None)  # Regenerated at the next document action.
        window.refresh_summary()
    except Exception:
        item.clear()
        item.update(previous)
        try:
            window.refresh_summary()
        except Exception:
            LOGGER.exception("Could not redraw the original quote after a manual-match display failure")
        raise
    _set_dirty(window, True)


class MatchedSizeEditor(QDialog):
    """Select a database size without changing the cabinet's actual dimensions."""
    def __init__(self, summary, item):
        super().__init__(summary)
        from dialog_style import DIALOG_COLORS, DIALOG_METRICS, style_dialog
        self.summary, self.window, self.item = summary, summary.window, item
        self.source_line_id = item.get("quote_line_id")
        self._recovered = None
        self._closed = self._busy = False
        self.setWindowTitle("修改柜体匹配尺寸")
        self.setObjectName("scheme2MatchedSizeDialog")
        rows = _manual_matched_size_rows(item)
        self.resize(580, min(640, 180 + len(rows) * 44))
        layout = QVBoxLayout(self)
        inset = DIALOG_METRICS["content_inset"]
        layout.setContentsMargins(inset, 0, inset, inset)
        layout.setSpacing(DIALOG_METRICS["spacing"])
        hint = QLabel("输入数据库中的尺寸（宽*深*高，mm）。实际产品规格、附件人工修改、折扣及运费保持不变。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setObjectName("scheme2MatchedSizeScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("scheme2MatchedSizeFields")
        scroll.setStyleSheet(
            f"QScrollArea#scheme2MatchedSizeScroll, QWidget#scheme2MatchedSizeFields "
            f"{{ background:{DIALOG_COLORS['background']}; border:0; }}")
        form = QFormLayout(content)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(DIALOG_METRICS["spacing"])
        self.inputs = []
        for index, text in enumerate(rows, 1):
            field = QLineEdit(text)
            field.setPlaceholderText("例如 800*600*2000")
            field.setAccessibleName(f"柜体{index}匹配尺寸（宽深高）")
            form.addRow(f"柜体{index}", field)
            self.inputs.append(field)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.confirm = buttons.addButton("重新取价", QDialogButtonBox.ButtonRole.AcceptRole)
        self.confirm.setObjectName("scheme2PrimaryAction")
        self.confirm.setAutoDefault(False)
        cancel = buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        cancel.setObjectName("scheme2PrimaryGhost")
        buttons.accepted.connect(self.start_reprice)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        style_dialog(self)

    def start_reprice(self):
        if self._busy:
            return
        try:
            if getattr(self.window, "_quote_scheme_read_only", False):
                raise ValueError("当前方案只读，请先建立修订方案后再修改匹配尺寸。")
            if getattr(self.window, "_scheme2_document_busy", False):
                raise ValueError("请等待当前报价单任务结束后再修改。")
            sizes = [_parse_manual_matched_size(field.text()) for field in self.inputs]
            worker_type = self.window._scheme2_api_worker_class
            if worker_type is None:
                raise ValueError("取价服务不可用，请重新打开客户端。")
            self._request_state = deepcopy(self.item)
            self._sizes = sizes
            self._recovered = None
            if not self.source_line_id or self.item.get("attachment_contract") != 2:
                endpoint, payload, environment = _manual_match_snapshot_request(self.item)
                self._recovery_environment = environment
                worker = worker_type(self.window.base_url() + endpoint, payload, self)
                callback = self._snapshot_ready
            else:
                worker = worker_type(self.window.base_url() + "/api/quotes/rematch-quick",
                                     {"quote_line_id": self.source_line_id, "matched_sizes": sizes}, self)
                callback = self._succeeded
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self._busy = True
        self.confirm.setEnabled(False)
        for field in self.inputs:
            field.setEnabled(False)
        self.status.setText("正在读取数据库价格并保存报价快照…")
        self._start_worker(worker, callback)

    def _start_worker(self, worker, callback):
        retained = getattr(self.window, "_scheme2_match_workers", None)
        if retained is None:
            retained = self.window._scheme2_match_workers = []
        retained.append(worker)
        worker.succeeded.connect(callback)
        worker.failed.connect(self._failed)

        def finished():
            if worker in retained:
                retained.remove(worker)
            worker.deleteLater()
            if getattr(self.window, "_scheme2_match_close_requested", False) and not retained:
                self.window._scheme2_match_close_requested = False
                self.window.close()

        worker.finished.connect(finished)
        worker.start()

    def _snapshot_ready(self, result):
        if self._closed:
            return
        try:
            if self.item != self._request_state or not any(current is self.item for current in self.window.draft_items):
                raise ValueError("取价期间订单已变化，原报价保留，请重新取价。")
            line_id = result.get("quote_line_id") if isinstance(result, dict) else None
            formula = result.get("formula_cost") if isinstance(result, dict) else None
            if (not isinstance(result, dict) or result.get("attachment_contract") != 2 or not isinstance(line_id, str)
                    or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", line_id)
                    or result.get("quote_id") != self._recovery_environment["quote_id"]
                    or not isinstance(formula, dict) or any(
                        not math.isfinite(_number(formula.get(key), float("nan")))
                        for key in ("material_cost", "auxiliary_cost", "labor_cost", "spray_cost"))):
                raise ValueError("柜体快照补全失败，原报价未修改。")
            self._recovered = dict(original_line_id=self.source_line_id, result=deepcopy(result),
                                   environment=self._recovery_environment)
            worker = self.window._scheme2_api_worker_class(self.window.base_url() + "/api/quotes/rematch-quick",
                {"quote_line_id": line_id, "matched_sizes": self._sizes}, self)
            self._start_worker(worker, self._succeeded)
        except Exception as exc:
            self._failed(str(exc))

    def _succeeded(self, result):
        if self._closed:
            return
        try:
            if self.item != self._request_state:
                raise ValueError("取价期间订单已变化，原报价保留，请重新取价。")
            source_id = self._recovered["result"]["quote_line_id"] if self._recovered else self.source_line_id
            _apply_manual_quick_match(self.window, self.item, result, source_id, self._sizes, self._recovered)
        except Exception as exc:
            self._failed(str(exc))
            return
        self.summary._refresh_product_table()
        self._closed = True
        self.accept()

    def _failed(self, message):
        if self._closed:
            return
        try:
            message = json.loads(message).get("message", message)
        except (ValueError, TypeError, AttributeError):
            pass
        if "not_found" in str(message):
            message = "取价接口尚未部署，请先更新 API 后重试。"
        self.status.setText(f"取价失败，原报价未修改：{message}")
        self._busy = False
        self.confirm.setEnabled(True)
        for field in self.inputs:
            field.setEnabled(True)

    def reject(self):
        self._closed = True  # A cancelled request may finish, but must never change the order.
        super().reject()


class AttachmentSummaryDialog(AttachmentEditor):
    # This separate order-wide summary retains its existing six-column layout.
    COL_FORMULA_AMOUNT = 3
    COL_AMOUNT = 4
    DEFAULT_SIZE = QSize(1560, 720)
    MINIMUM_SIZE = QSize(760, 460)
    PRODUCT_BASE_HEADERS = ("序号", "名称", "规格型号(W*D*H)", "数量", "单位", "折后单价", "折后总价",
                           "原价单价", "原价总价", "匹配尺寸", "柜体原价")
    MATCHED_SIZE_COLUMN = 9
    CABINET_ORIGINAL_COLUMN = 10
    CABINET_ORIGINAL_TOOLTIP = "单台／单套柜体折前原价，不含附件、材料差价及运费；并柜为各子柜原价之和，不乘订单数量。"
    MATCHED_SIZE_LINK_COLOR = "#2563EB"
    PRODUCT_BASE_COLUMN_WIDTHS = (50, 100, 170, 60, 50, 95, 95, 95, 95, 180, 100)
    PRODUCT_TAIL_HEADERS = ("运费", "折扣")
    PRODUCT_TAIL_COLUMN_WIDTHS = (80, 60)
    ATTACHMENT_COLUMN_MIN_WIDTH = 90
    ATTACHMENT_COLUMN_MAX_WIDTH = 240
    DETAIL_COLUMN_WIDTHS = (160, 210, 90, 110, 110, 100)
    CELL_HORIZONTAL_PADDING = 8
    PRODUCT_ROW_HEIGHT = 48
    HEADER_HEIGHT = 42
    SECTION_TITLE_HEIGHT = 28
    SPLITTER_HANDLE_WIDTH = 8
    PANEL_MIN_HEIGHT = 140
    PRINT_FONT_POINTS = 9
    PRINT_COLUMN_POINTS = 80
    PRINT_BORDER_WIDTH = .7
    PRINT_CELL_PADDING = 3
    PRINT_TITLE_SPACE_POINTS = 48
    PRINT_MAX_PAGE = 9999
    PRINT_PRODUCT_ANCHOR_POINTS = (32, 85, 115, 48)
    PRINT_DETAIL_ANCHOR_POINTS = (100, 150)

    def __init__(self, window):
        # Reuse the shell; only sale-price edits propagate to matching rows.
        super().__init__(window, {"attachments": []}, include_cabinet=False)
        self.setWindowTitle("附件汇总")
        self.findChild(QLabel, "scheme2AttachmentEditorTitle").setText("附件汇总")
        self.findChild(QToolButton, "scheme2AttachmentEditorClose").setToolTip("关闭（单价修改已自动保存）")
        header_layout = self.findChild(QFrame, "scheme2AttachmentEditorHeader").layout()
        self.print_button = QPushButton("打印")
        self.print_button.setAutoDefault(False)
        self.print_button.setObjectName("scheme2PrimaryGhost")
        self.print_button.setAccessibleName("打印附件汇总")
        self.print_button.setToolTip("设置打印机、纸张、页码及份数后，打印完整产品报价和附件明细")
        self.print_button.setFixedHeight(self.findChild(QToolButton, "scheme2AttachmentEditorClose").height())
        self.print_button.setEnabled(bool(window.draft_items))
        self.print_button.clicked.connect(self.print_summary)
        header_layout.insertWidget(header_layout.count() - 1, self.print_button)
        # Reference layout: product quotation and its fee audit above detail.
        # Retain the shared shell, resize grip and attachment price controls.
        self.setStyleSheet(self.styleSheet() + """
            QTableWidget#scheme2AttachmentSummaryProducts, QTableWidget#scheme2AttachmentEditorTable {
                background:#FFFFFF; color:#2A3541; border:0; gridline-color:#D7DCE3; outline:0; font-size:12px;
            }
            QTableWidget#scheme2AttachmentSummaryProducts::item, QTableWidget#scheme2AttachmentEditorTable::item {
                padding:6px 8px; border:0;
            }
            QTableWidget#scheme2AttachmentSummaryProducts QHeaderView::section,
            QTableWidget#scheme2AttachmentEditorTable QHeaderView::section {
                background:#E6F1FB; color:#1F3A6A; border:1px solid #D7DCE3; padding:7px 8px; font-size:12px; font-weight:600;
            }
            QLabel#scheme2AttachmentSummaryProductsTitle, QLabel#scheme2AttachmentSummaryDetailsTitle {
                color:#1F3A6A; background:#F6F7F9; padding:4px 8px; font-weight:600;
            }
        """)
        shell_layout = self.findChild(QFrame, "scheme2AttachmentEditorShell").layout()
        shell_layout.removeWidget(self.table)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(self.SPLITTER_HANDLE_WIDTH)
        self._product_columns = _attachment_summary_columns(window.draft_items)
        names, show_material, show_difference = self._product_columns
        extra_headers = (("材料差价",) if show_material else ()) + (("附件差额",) if show_difference else ())
        self.product_headers = self.PRODUCT_BASE_HEADERS + names + extra_headers + self.PRODUCT_TAIL_HEADERS
        self.product_table = QTableWidget(0, len(self.product_headers))
        self.product_table.setObjectName("scheme2AttachmentSummaryProducts")
        self.product_table.setHorizontalHeaderLabels(self.product_headers)
        self.product_table.horizontalHeaderItem(self.MATCHED_SIZE_COLUMN).setToolTip(
            "左键点击修改数据库匹配尺寸（宽*深*高，mm）并重新取价；不改变实际规格及附件；并柜逐柜填写。")
        self.product_table.horizontalHeaderItem(self.CABINET_ORIGINAL_COLUMN).setToolTip(self.CABINET_ORIGINAL_TOOLTIP)
        self.product_table.cellClicked.connect(self._edit_matched_size)
        self.product_table.verticalHeader().hide()
        self.product_table.setShowGrid(True)
        self.product_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.product_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.product_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.product_table.horizontalHeader().setFixedHeight(self.HEADER_HEIGHT)
        self.product_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.product_table.ensurePolished()
        metrics = self.product_table.fontMetrics()
        attachment_widths = tuple(min(self.ATTACHMENT_COLUMN_MAX_WIDTH,
                                      max(self.ATTACHMENT_COLUMN_MIN_WIDTH,
                                          metrics.horizontalAdvance(name) + self.CELL_HORIZONTAL_PADDING * 4))
                                  for name in names + extra_headers)
        widths = self.PRODUCT_BASE_COLUMN_WIDTHS + attachment_widths + self.PRODUCT_TAIL_COLUMN_WIDTHS
        for column, width in enumerate(widths):
            self.product_table.setColumnWidth(column, width)
        self.product_table.setToolTip("柜体原价为单台／单套折前价，不含附件、材料差价及运费；附件列仍按当前折扣口径显示，不能与柜体原价直接相加作为折后单价。折后总价=折后单价×数量；原价总价=原价单价×数量。")
        for title, object_name, table in (
            ("产品报价", "scheme2AttachmentSummaryProductsTitle", self.product_table),
            ("附件明细", "scheme2AttachmentSummaryDetailsTitle", self.table),
        ):
            panel = QWidget()
            panel.setMinimumHeight(self.PANEL_MIN_HEIGHT)
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(0)
            label = QLabel(title)
            label.setObjectName(object_name)
            label.setFixedHeight(self.SECTION_TITLE_HEIGHT)
            panel_layout.addWidget(label)
            panel_layout.addWidget(table, 1)
            splitter.addWidget(panel)
        shell_layout.addWidget(splitter, 1)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        self.table.setShowGrid(True)
        self.table.horizontalHeader().setFixedHeight(self.HEADER_HEIGHT)
        self.table.setColumnCount(6)
        self.table.showColumn(self.COL_UNIT_AMOUNT)
        self.table.setHorizontalHeaderLabels(("名称", "尺寸 / 规格", "数量", "成本", "金额", "单价"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate(self.DETAIL_COLUMN_WIDTHS):
            self.table.setColumnWidth(column, width)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.table.cellClicked.disconnect(self.edit_missing_dimensions)
        self.table.setToolTip("修改折前单价后，同步当前汇总分组对应的附件及报价；不修改成本，其他分组不受影响。")
        self._summary_rows = _all_attachment_rows(window.draft_items)
        for index, row in enumerate(self._summary_rows):
            self.table.insertRow(index)
            self.table.setRowHeight(index, 42)
            values = (row["name"], row["specification"], f"{row['quantity']:g}",
                      _money(row["cost"]), _money(row["amount"]),
                      "")
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column >= 2:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(index, column, cell)
            price = _double_click_edit_spin()
            price.setObjectName("scheme2AttachmentEditorAmount")
            price.setAccessibleName("单价")
            price.setDecimals(2)
            price.setRange(-999999.99, 999999.99)
            price.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            price.setAlignment(Qt.AlignmentFlag.AlignRight)
            price.setKeyboardTracking(False)
            price.setValue(row["unit_price"])
            price.setEnabled(not row["pending"])
            price.setToolTip("请先补充附件尺寸" if row["pending"] else "左键双击修改折前单价；仅同步当前汇总分组对应的附件")
            self.table.setCellWidget(index, 5, price)
            price.valueChanged.connect(lambda value, target=index: self._unit_price_changed(target, value))
        self.product_table.ensurePolished()
        self._refresh_product_table()
        self.product_table.horizontalHeader().sectionResized.connect(
            lambda column, _old, _new: self._refresh_product_table()
            if column in (2, self.MATCHED_SIZE_COLUMN) else None)
        available = self.screen().availableGeometry()
        self.resize(max(self.MINIMUM_SIZE.width(), min(self.DEFAULT_SIZE.width(), available.width() - 32)),
                    max(self.MINIMUM_SIZE.height(), min(self.DEFAULT_SIZE.height(), available.height() - 32)))

    def _refresh_product_table(self):
        items = self.window.draft_items
        with QSignalBlocker(self.product_table):
            self.product_table.setRowCount(len(items) + 1)
            total_quantity = total_amount = total_original_amount = 0.0
            for index, item in enumerate(items):
                values = _attachment_summary_product_values(item, index + 1, self._product_columns)
                total_quantity += values[3]
                total_amount = money_sum((total_amount, values[6]))
                total_original_amount = money_sum((total_original_amount, values[8]))
                self.product_table.setRowHeight(index, self.PRODUCT_ROW_HEIGHT)
                for column, value in enumerate(values):
                    text = _money(value) if 5 <= column < len(values) - 1 and column != self.MATCHED_SIZE_COLUMN else (
                        f"{value:.2f}" if column == len(values) - 1 else f"{value:g}" if column == 3 else str(value))
                    tooltip = text
                    if column == 2 and self.product_table.fontMetrics().horizontalAdvance(text) > (
                        self.product_table.columnWidth(column) - self.CELL_HORIZONTAL_PADDING * 2
                    ):
                        parts = re.split(r"([*×xX])", text)
                        if len(parts) == 5:
                            text = "".join(parts[:4]) + "\n" + parts[4]
                    cell = QTableWidgetItem(text)
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    cell.setToolTip(tooltip)
                    if column == self.CABINET_ORIGINAL_COLUMN:
                        cell.setToolTip(text + "\n" + self.CABINET_ORIGINAL_TOOLTIP)
                    if column == self.MATCHED_SIZE_COLUMN and not getattr(self.window, "_quote_scheme_read_only", False):
                        cell.setForeground(QColor(self.MATCHED_SIZE_LINK_COLOR))
                        font = cell.font()
                        font.setUnderline(True)
                        cell.setFont(font)
                        cell.setToolTip(text + "\n左键点击修改匹配尺寸并重新取价")
                    cell.setTextAlignment((Qt.AlignmentFlag.AlignLeft if column in (1, 2, self.MATCHED_SIZE_COLUMN)
                                           else Qt.AlignmentFlag.AlignRight if column >= 5
                                           else Qt.AlignmentFlag.AlignCenter) | Qt.AlignmentFlag.AlignVCenter)
                    self.product_table.setItem(index, column, cell)
                self.product_table.resizeRowToContents(index)
                self.product_table.setRowHeight(index, max(self.PRODUCT_ROW_HEIGHT, self.product_table.rowHeight(index)))
            footer = len(items)
            self.product_table.setRowHeight(footer, self.PRODUCT_ROW_HEIGHT)
            for column in range(len(self.product_headers)):
                text = "合计" if column == 1 else f"{total_quantity:g}" if column == 3 else (
                    _money(total_amount) if column == 6 else _money(total_original_amount) if column == 8 else "")
                cell = QTableWidgetItem(text)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                font = cell.font()
                font.setBold(True)
                cell.setFont(font)
                self.product_table.setItem(footer, column, cell)

    def _edit_matched_size(self, row, column):
        if column != self.MATCHED_SIZE_COLUMN or not 0 <= row < len(self.window.draft_items):
            return
        if getattr(self.window, "_quote_scheme_read_only", False):
            QMessageBox.warning(self, "修改匹配尺寸", "当前方案只读，请先建立修订方案后再修改。")
            return
        if getattr(self.window, "_scheme2_document_busy", False):
            QMessageBox.warning(self, "修改匹配尺寸", "请等待当前报价单任务结束后再修改。")
            return
        editor = MatchedSizeEditor(self, self.window.draft_items[row])
        self._manual_match_dialog = editor
        editor.exec()

    def _unit_price_changed(self, index, value):
        changed = self._summary_rows[index]
        if changed["pending"]:
            return
        _apply_attachment_summary_price(self.window.draft_items, changed["identity"], value, changed["members"])
        for row_index, row in enumerate(self._summary_rows):
            if row is not changed:
                continue
            row["unit_price"] = value
            row["amount"] = money_sum(money_product(_popup_quick_amount(source), item.get("quantity", 1))
                                       for item, source in row["members"])
            self.table.item(row_index, self.COL_AMOUNT).setText(_money(row["amount"]))
            with QSignalBlocker(self.table.cellWidget(row_index, 5)):
                self.table.cellWidget(row_index, 5).setValue(value)
        self.window.refresh_summary()
        self._refresh_product_table()

    def _commit_print_edits(self):
        # Keyboard tracking is off: include a price still being typed when Print is clicked.
        for row in range(self.table.rowCount()):
            price = self.table.cellWidget(row, 5)
            if price is not None:
                price.interpretText()

    def _print_document(self, printer):
        document = QTextDocument()
        document.documentLayout().setPaintDevice(printer)
        document.setDefaultFont(QFont("Microsoft YaHei", self.PRINT_FONT_POINTS))
        option = document.defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        document.setDefaultTextOption(option)
        document.setDocumentMargin(0)
        page_size = QSizeF(printer.pageLayout().paintRectPixels(printer.resolution()).size())
        # Measure whole rows without page breaks, then partition them before printing.
        document.setPageSize(QSizeF(page_size.width(), 1e9))
        printable_width = printer.pageLayout().paintRect(QPageLayout.Unit.Point).width()
        sections = []
        for title, table, anchor_widths in (
            ("产品报价", self.product_table, self.PRINT_PRODUCT_ANCHOR_POINTS),
            ("附件明细", self.table, self.PRINT_DETAIL_ANCHOR_POINTS),
        ):
            headers = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
            rows = []
            for row in range(table.rowCount()):
                values = []
                for column in range(table.columnCount()):
                    widget = table.cellWidget(row, column)
                    cell = table.item(row, column)
                    values.append(_money(widget.value()) if isinstance(widget, QDoubleSpinBox)
                                  else cell.text() if cell is not None else "")
                rows.append(values)
            anchors = list(range(len(anchor_widths)))
            # Keep identifying columns on every horizontal band instead of shrinking a wide table.
            capacity = max(1, int((printable_width - sum(anchor_widths)) / self.PRINT_COLUMN_POINTS))
            remaining = list(range(len(anchors), table.columnCount()))
            bands = [remaining[i:i + capacity] for i in range(0, len(remaining), capacity)] or [[]]
            for band_index, band in enumerate(bands, 1):
                columns = anchors + band
                widths = (*anchor_widths, *(self.PRINT_COLUMN_POINTS for _ in band))
                total_width = sum(widths)
                suffix = f"（{band_index}/{len(bands)}）" if len(bands) > 1 else ""
                header = ''.join(f'<th width="{width * 100 / total_width:.2f}%">{html.escape(headers[c])}</th>'
                                 for c, width in zip(columns, widths))
                body = []
                for values in rows:
                    cells = ''.join(f'<td align="{"left" if c < len(anchors) else "right"}">'
                                    f'{html.escape(values[c]).replace(chr(10), "<br>")}</td>' for c in columns)
                    body.append(f'<tr>{cells}</tr>')
                sections.append((title + suffix, header, body))
        self._set_print_html(document, sections, page_breaks=False)
        tables = [frame for frame in document.rootFrame().childFrames() if hasattr(frame, "columns")]
        pages = []
        for (title, header, body), table in zip(sections, tables):
            layout = document.documentLayout()
            tops = [min(layout.blockBoundingRect(table.cellAt(row, c).firstCursorPosition().block()).top()
                        for c in range(table.columns())) for row in range(table.rows())]
            bottom = layout.frameBoundingRect(table).bottom()
            header_height = tops[1] - tops[0] if len(tops) > 1 else bottom - tops[0]
            budget = page_size.height() - header_height - self.PRINT_TITLE_SPACE_POINTS * printer.resolution() / 72
            chunk, used = [], 0
            for index, row_html in enumerate(body, 1):
                height = (tops[index + 1] if index + 1 < len(tops) else bottom) - tops[index]
                if height > budget:
                    raise RuntimeError("表格内容过长，无法在当前纸张完整排版，请选择更大的纸张。")
                if chunk and used + height > budget:
                    pages.append((title, header, chunk))
                    chunk, used = [], 0
                chunk.append(row_html)
                used += height
            pages.append((title, header, chunk))
        document.setPageSize(page_size)
        self._set_print_html(document, pages, page_breaks=True)
        return document

    def _set_print_html(self, document, sections, *, page_breaks):
        tables_html = []
        for index, (title, header, rows) in enumerate(sections):
            page_break = ' style="page-break-before:always"' if page_breaks and index else ''
            tables_html.append(f'<h2{page_break}>{title}</h2>'
                               f'<table width="100%" cellspacing="0" cellpadding="4" border="1">'
                               f'<thead><tr>{header}</tr></thead>{"".join(rows)}</table>')
        document.setHtml(f'''<html><head><style>
            body {{font-family:'Microsoft YaHei';font-size:{self.PRINT_FONT_POINTS}pt;color:#202B38}}
            h2 {{font-size:12pt;color:#1F3A6A}} table {{border-collapse:collapse}}
            th {{background:#E6F1FB}} th,td {{border-color:#64748B}}
            </style></head><body>{''.join(tables_html)}</body></html>''')
        # Explicit solid cell borders; Qt scales these logical-pixel metrics to printer DPI.
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        for table in document.rootFrame().childFrames():
            if not hasattr(table, "columns"):
                continue
            border = self.PRINT_BORDER_WIDTH
            format_ = table.format()
            format_.setBorder(border)
            format_.setBorderBrush(QColor("#64748B"))
            format_.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
            format_.setCellPadding(self.PRINT_CELL_PADDING)
            format_.setBorderCollapse(True)
            table.setFormat(format_)
            for row in range(table.rows()):
                for column in range(table.columns()):
                    cell = table.cellAt(row, column)
                    cell_format = cell.format().toTableCellFormat()
                    cell_format.setBorder(border)
                    cell_format.setBorderBrush(QColor("#64748B"))
                    cell_format.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
                    cell.setFormat(cell_format)
        cursor.endEditBlock()

    def print_summary(self):
        if not self.window.draft_items:
            return
        self.print_button.setEnabled(False)
        try:
            self._commit_print_edits()
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setPageOrientation(QPageLayout.Orientation.Landscape)
            dialog = QPrintDialog(printer, self)
            dialog.setWindowTitle("打印附件汇总")
            dialog.setOption(QPrintDialog.PrintDialogOption.PrintPageRange, True)
            # Layout/page count changes with paper settings; don't cap ranges at the old layout.
            dialog.setMinMax(1, self.PRINT_MAX_PAGE)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            # Paper/orientation/margins may have changed in the native properties dialog.
            document = self._print_document(printer)
            if printer.printRange() == printer.PrintRange.PageRange:
                page_count = document.pageCount()
                if printer.fromPage() > page_count:
                    raise RuntimeError(f"当前纸张设置共 {page_count} 页，请重新选择打印页码。")
                printer.setFromTo(printer.fromPage(), min(printer.toPage(), page_count))
            document.print_(printer)
            if printer.printerState() == printer.PrinterState.Error:
                raise RuntimeError("打印机返回错误，请检查打印机连接和纸张设置。")
        except Exception as exc:
            LOGGER.exception("Attachment summary printing failed")
            QMessageBox.warning(self, "附件汇总打印失败", str(exc))
        finally:
            self.print_button.setEnabled(bool(self.window.draft_items))

    def accept(self):
        QDialog.accept(self)


class _SchemePencilSpinBox(QDoubleSpinBox):
    def __init__(self, display_decimals=2, parent=None):
        super().__init__(parent)
        self._display_decimals = display_decimals
        self.lineEdit().setTextMargins(0, 0, 18, 0)

    def textFromValue(self, value):
        return f"{value:.{self._display_decimals}f}"

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#5F5E5A"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x = self.width() - 15
        y = self.height() // 2
        painter.drawLine(QPoint(x - 4, y + 4), QPoint(x + 4, y - 4))
        painter.drawLine(QPoint(x - 2, y + 6), QPoint(x + 6, y - 2))
        painter.drawLine(QPoint(x - 4, y + 4), QPoint(x - 2, y + 6))


class FaceDiscountEditor(QDialog):
    def __init__(self, window, item, target_items=None):
        super().__init__(window)
        self.window = window
        self.item = item
        self.target_items = list(target_items or [item])
        self.setWindowTitle("面价折扣")
        self.setObjectName("scheme2DiscountDialog")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(348, 247)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        shell = QFrame()
        shell.setObjectName("scheme2DiscountShell")
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(14, 0, 14, 12)
        layout.setSpacing(8)
        outer.addWidget(shell)
        header = QFrame()
        header.setObjectName("scheme2DiscountHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 8, 0, 8)
        product = _cost_product(item)
        title = QLabel(f"{product}统一面价折扣" if len(self.target_items) > 1 else "面价折扣")
        title.setObjectName("scheme2DialogTitle")
        close = QToolButton()
        close.setObjectName("scheme2DiscountClose")
        close.setText("×")
        close.setAccessibleName("关闭面价折扣")
        close.setFixedSize(26, 26)
        close.clicked.connect(self.reject)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(close)
        layout.addWidget(header)
        base = _row_values(item)[13]
        material_difference = _material_difference_amount(item)
        base_row = QHBoxLayout()
        base_row.addWidget(QLabel("原面价"))
        base_row.addStretch(1)
        base_value = QLabel(f"{_money(base)} 元")
        base_value.setObjectName("scheme2DiscountBase")
        base_row.addWidget(base_value)
        layout.addLayout(base_row)
        discount_label = QLabel("折扣（如 0.85 / 85%）")
        discount_label.setObjectName("scheme2DiscountHint")
        layout.addWidget(discount_label)
        self.discount = _SchemePencilSpinBox(2)
        self.discount.setObjectName("scheme2DiscountInput")
        self.discount.setRange(0.01, 10)
        self.discount.setDecimals(4)
        self.discount.setSingleStep(.01)
        self.discount.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.discount.setValue(_number(item.get("quick_discount", 1), 1))
        layout.addWidget(self.discount)
        preview_frame = QFrame()
        preview_frame.setObjectName("scheme2DiscountPreview")
        preview_layout = QHBoxLayout(preview_frame)
        preview_layout.setContentsMargins(10, 0, 10, 0)
        preview_layout.addWidget(QLabel("折后面价"))
        preview_layout.addStretch(1)
        self.preview = QLabel()
        self.preview.setObjectName("scheme2DiscountPreviewValue")
        preview_layout.addWidget(self.preview)
        layout.addWidget(preview_frame)
        self.discount.valueChanged.connect(
            lambda value: self.preview.setText(f"{_money(_row_values({**item, 'quick_discount': value})[15])} 元")
        )
        self.discount.valueChanged.emit(self.discount.value())
        actions = QHBoxLayout()
        confirm = QPushButton("确定")
        confirm.setObjectName("scheme2PrimaryAction")
        cancel = QPushButton("取消")
        cancel.setObjectName("scheme2DiscountCancel")
        confirm.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        actions.addWidget(confirm)
        actions.addWidget(cancel)
        actions.addStretch(1)
        layout.addLayout(actions)

    def accept(self):
        for item in self.target_items:
            item["quick_discount"] = self.discount.value()
        self.window.refresh_summary()
        super().accept()


def _printable_quote_html(window, font_step=0, document=None) -> str:
    from quote_order_nature import label as nature_label
    company = html.escape(str(getattr(window, "scheme2_company", None).currentText() if getattr(window, "scheme2_company", None) is not None else ""))
    scheme_number = str(getattr(window, "_quote_scheme_id", "") or "").strip()
    order_number = html.escape(scheme_number or str(getattr(window, "scheme2_order_number", None).text() if getattr(window, "scheme2_order_number", None) is not None else ""))
    quote_date = str(getattr(window, "_quote_scheme_quote_date", "") or date.today().isoformat())
    if document is not None:
        company = html.escape(document['customer'])
        order_number = html.escape(document['scheme_no'] + f" · V{document['quote_version']}")
        quote_date = document['quote_date']
    rows = []
    total = 0.0
    for index, item in enumerate(document['items'] if document is not None else getattr(window, "draft_items", []), 1):
        values = _row_values(item) if document is None else None
        amount = _number(values[16]) if values is not None else item['total']
        total += amount
        remark = _quote_item_remark(item, preserve_existing=_preserve_quote_remark(window)) if document is None else item['remark']
        cells = ((index, values[1], values[3], values[11], "台", f"{_number(values[15]):,.2f}", f"{amount:,.2f}", remark)
                 if document is None else (index,item['name'],item['specification'],item['quantity'],item['unit'],f"{item['unit_price']:,.2f}",f"{amount:,.2f}",remark))
        rows.append("<tr>" + "".join(f"<td>{html.escape(str(value)).replace(chr(10), '<br>')}</td>" for value in cells) + "</tr>")
    return f"""
    <html><head><style>
    body{{font-family:'Microsoft YaHei UI';font-size:{10 + font_step}pt;color:#202B38}}
    h1{{text-align:center;font-size:{18 + font_step}pt}} table{{width:100%;border-collapse:collapse}}
    th,td{{border:1px solid #64748B;padding:6px;text-align:center}} th{{background:#DCE8F7}}
    .meta td{{text-align:left}} .total{{font-weight:600}}
    </style></head><body><table class="meta">
    <tr><th>报价单</th><td>{order_number}</td><td colspan="6"></td></tr>
    <tr><th>日期</th><td>{quote_date}</td><td colspan="6"></td></tr>
    <tr><th>订单性质</th><td>{nature_label(window)}</td><td colspan="6"></td></tr><tr><td colspan="8">&nbsp;</td></tr>
    <tr><th>买方</th><td>{company}</td><th>卖方</th><td colspan="5">浙江京能电力设备有限公司</td></tr>
    <tr><th>地址</th><td></td><th>地址</th><td colspan="5">杭州临安横畈工业功能区桑园路18号</td></tr>
    <tr><th>电话</th><td></td><th>电话</th><td colspan="5">0571-88520091</td></tr>
    <tr><th>传真</th><td></td><th>传真</th><td colspan="5">0571-88520077</td></tr>
    <tr><th>邮箱</th><td></td><th>邮箱</th><td colspan="5"></td></tr><tr><td colspan="8">&nbsp;</td></tr>
    <tr><th>序号</th><th>名称</th><th>规格型号(W*D*H)</th><th>数量</th><th>单位</th><th>折后单价</th><th>折后总价</th><th>备注</th></tr>
    {''.join(rows)}<tr class="total"><td></td><td>合计</td><td colspan="4"></td><td>{total:,.2f}</td><td></td></tr></table></body></html>
    """


def _print_quote(window):
    from quote_order_nature import require_selected
    if not require_selected(window): return
    _commit_quote_text_editor(window)
    if getattr(window,'_name_scope_foreign',False):
        QMessageBox.information(window,'仅可查看','他人的报价仅可查看，不能打印或导出。');return
    if not getattr(window, "draft_items", []):
        QMessageBox.warning(window, "报价清单为空", "请先将至少一个柜型加入报价清单。")
        return
    prepare = getattr(window, 'quote_scheme_prepare_print', None)
    if callable(prepare) and not prepare(): return
    try:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, window)
        dialog.setWindowTitle("打印报价单")
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        document = QTextDocument(window)
        document.setHtml(_printable_quote_html(window))
        document.print_(printer)
        if printer.printerState() == printer.PrinterState.Error:
            QMessageBox.warning(window, '打印失败', '打印未完成，报价保持原状态，请检查打印机后重试。')
            return
        callback = getattr(window, "quote_scheme_print_succeeded", None)
        if callable(callback): callback()
    finally:
        release = getattr(window, 'quote_scheme_export_finished', None)
        if callable(release): release()


def _quote_unit_price_changed(window, row, column):
    # Filling the table emits cellChanged too; never redraw from that signal.
    if getattr(window, "_scheme2_refreshing_quote", False) or column != 5 or row < 10:
        return
    if getattr(window, "_quote_scheme_read_only", False):
        _refresh_quote_page(window)
        return
    items = getattr(window, "draft_items", [])
    index = row - 10
    if not 0 <= index < len(items):
        return
    cell = window.scheme2_quote_preview.item(row, column)
    unit_price = _number(cell.text().replace(",", ""), -1) if cell is not None else -1
    item = items[index]
    discounted_face_price = unit_price - _material_difference_amount(item)
    try:
        from quick_discount_rules import quick_order_line_breakdown
    except ModuleNotFoundError:  # Package import used by focused tests.
        from .quick_discount_rules import quick_order_line_breakdown
    quantity = max(1, int(_number(item.get("quantity", 1), 1)))
    freight = quick_freight_fee(item)
    ganged_count = _number(item.get("ganged_cabinet_count"), 1)
    if ganged_count <= 1 and isinstance(item.get("ganged_cabinets"), list):
        ganged_count = max(1, len(item["ganged_cabinets"]))
    zero = quick_order_line_breakdown(
        _quick(item), item.get("attachments", []), 0, quantity, ganged_count, freight,
    )["equivalent_unit_total"]
    full = quick_order_line_breakdown(
        _quick(item), item.get("attachments", []), 1, quantity, ganged_count, freight,
    )["equivalent_unit_total"]
    discountable = money_sum((full, -zero))
    if discounted_face_price < 0 or discountable <= 0:
        _refresh_quote_page(window)
        return
    fixed = money_sum((zero, _material_difference_amount(item)))
    if money(unit_price) < fixed:
        _refresh_quote_page(window)
        return
    items[index]["quick_discount"] = float((Decimal(str(money(unit_price))) - Decimal(str(fixed)))
                                            / Decimal(str(discountable)))
    items[index]["pricing_basis"] = PRICING_BASIS
    window.refresh_summary()


def _update_quote_item_name(window, item, text):
    name = text.strip()
    if not name:
        return False
    item["name"] = name
    window.refresh_summary()
    _schedule_order_workspace_save(window)
    return True


def _quote_name_changed(window, row, column):
    if getattr(window, "_scheme2_refreshing_quote", False) or column != 1 or row < 10:
        return
    if getattr(window, "_quote_scheme_read_only", False):
        _refresh_quote_page(window)
        return
    items = getattr(window, "draft_items", [])
    index = row - 10
    if not 0 <= index < len(items):
        return
    cell = window.scheme2_quote_preview.item(row, column)
    if not _update_quote_item_name(window, items[index], cell.text() if cell is not None else ""):
        _refresh_quote_page(window)


def _quote_cell_changed(window, row, column):
    if column == 1:
        _quote_name_changed(window, row, column)
    elif column == 5:
        _quote_unit_price_changed(window, row, column)
    elif column == 7:
        _quote_remark_changed(window, row, column)


def _quote_remark_changed(window, row, column):
    if getattr(window, "_scheme2_refreshing_quote", False) or column != 7 or row < 10:
        return
    if (getattr(window, "_quote_scheme_read_only", False) or getattr(window, "_qm_view_history", False)
            or getattr(window, "_name_scope_foreign", False) or getattr(window, "_scheme2_document_busy", False)):
        _refresh_quote_page(window)
        return
    items = getattr(window, "draft_items", [])
    if not 0 <= row-10 < len(items):
        return
    cell = window.scheme2_quote_preview.item(row, column)
    item = items[row-10]
    item["quote_remark_manual"] = True
    _synchronize_export_remark(item, cell.text() if cell is not None else "")
    window.refresh_summary()
    _schedule_order_workspace_save(window)


def _quote_remark_readonly(window):
    return (getattr(window, "_quote_scheme_read_only", False) or getattr(window, "_qm_view_history", False)
            or getattr(window, "_name_scope_foreign", False))


def _preserve_quote_remark(window):
    if _quote_remark_readonly(window):
        return True
    manager = getattr(window, 'quote_management', None)
    versions = (getattr(manager, 'state', {}) or {}).get('versions') or []
    current = versions[-1] if versions else {}
    # A formatter upgrade is not an operator-confirmed quotation revision.
    # Keep the saved text in confirmed versions, including the latest one.
    return bool(current.get('sealed') or current.get('confirmed')) and not current.get('pending_confirmation')


def _commit_quote_text_editor(window):
    """Commit editors and current automatic charges before freezing a document."""
    focus = getattr(window, "focusWidget", lambda: None)()
    if isinstance(focus, (QLineEdit, QPlainTextEdit)):
        focus.clearFocus()
    if not _quote_remark_readonly(window):
        changed = [sync_item_freight(item) for item in getattr(window, 'draft_items', [])]
        if any(changed): window.refresh_summary()


class _QuoteRemarkDelegate(QStyledItemDelegate):
    """Edit the complete remark in place, including multiline text and blanks."""
    def createEditor(self, parent, option, index):
        editor = QPlainTextEdit(parent); editor.setObjectName("scheme2QuoteRemarkEditor")
        editor.setTabChangesFocus(True)
        editor.setToolTip("整段备注可人工修改；Ctrl+Enter 保存，Esc 取消")
        return editor

    def setEditorData(self, editor, index):
        editor.setPlainText(str(index.data(Qt.ItemDataRole.EditRole) or ""))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText(), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor, option, index):
        # A long configuration row can be taller than a small viewport. Keep
        # its text editor inside that viewport and let the editor scroll.
        bounds = editor.parentWidget().rect()
        visible = option.rect.intersected(bounds)
        if not visible.isEmpty():
            editor.setGeometry(visible)
        else:
            super().updateEditorGeometry(editor, option, index)

    def eventFilter(self, editor, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept(); return True
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.commitData.emit(editor); self.closeEditor.emit(editor)
                return True
            return False
        return super().eventFilter(editor, event)


def _quote_export_items_snapshot(window, items=None):
    """Freeze the exact customer-visible quote rows at export-click time."""

    _commit_quote_text_editor(window)
    exported = deepcopy(getattr(window, "draft_items", []) if items is None else items)
    from quote_order_nature import current as current_nature
    for number, item in enumerate(exported, 1):
        if is_standalone(item) and not standalone_ready(item):
            raise ValueError(f"第{number}行独立附件（{item.get('name') or '未命名'}）尚未完善规格及成本参数，请先编辑该行附件。")
        if not _quote_remark_readonly(window):
            _remove_zero_quantity_installation_boards(item)
            sync_item_freight(item)
            item['manufacturing_cost_basis'] = MANUFACTURING_BASIS
            item['tax_cost_basis'] = TAX_COST_BASIS
            item['gross_margin_basis'] = GROSS_MARGIN_BASIS
        item['quote_order_nature'] = current_nature(window)
        item["pricing_basis"] = PRICING_BASIS
        attachment_rows = [
            row for row in item.get("attachments", []) if isinstance(row, dict)
        ]
        quick_snapshot, _ = _quote_with_popup_attachment_fee(
            _quick(item), attachment_rows, _popup_quick_amount,
        )
        base = quick_discount_breakdown(quick_snapshot, attachment_rows, 1)["base_price"]
        quick_snapshot["base_price"] = base
        quick_snapshot["attachment_fee"] = money_sum(_popup_quick_amount(row) for row in attachment_rows)
        quick_snapshot["total_cost"] = money_sum((base, quick_snapshot["attachment_fee"]))
        formula_snapshot, _ = _quote_with_popup_attachment_fee(
            _formula(item), attachment_rows, _popup_formula_amount,
        )
        item["quick"] = quick_snapshot
        item["formula"] = _formula_with_manufacturing(item, formula_snapshot)
        if item["formula"].get("tax_cost_error"):
            raise ValueError(f"第{number}行：{item['formula']['tax_cost_error']}")
        legacy_costs=_quote_remark_readonly(window) and not item['formula'].get('cost_allocation')
        if legacy_costs:item['preserve_legacy_cost_classes']=True
        else:item.pop('preserve_legacy_cost_classes',None)
        if not _quote_remark_readonly(window) or item['formula'].get('cost_allocation'):
            item['formula']=with_cost_allocation(item['formula'],attachment_rows,strict=not _quote_remark_readonly(window))
        if (item['formula'].get('cost_allocation') or {}).get('complete'):
            item.pop('cost_detail_rows',None);_detail_rows(item)
        missing = missing_management_costs(item["formula"])
        if missing:
            labels = {"material_cost": "材料成本", "auxiliary_cost": "辅材成本", "labor_cost": "柜体人工成本",
                      "attachment_fee": "附件成本", "spray_cost": "喷涂费用"}
            raise ValueError(f"第{number}行柜体成本分项缺失（{'、'.join(labels[key] for key in missing)}），请重新计算整柜")
        values = _row_values(item)
        quick = _quick(item)
        display = {
            "name": str(values[1]),
            "specification": str(values[3]),
            "quantity": _number(values[11], 1),
            "unit": item.get('unit', '件') if is_standalone(item) else "台",
            "unit_price": _number(values[15]),
            "discount": _number(values[14], 1),
            "total": _number(values[16]),
            "attachment_face_price": values[23],
            "material_difference": values[22],
            "thickness_surcharge": thickness_surcharge_amount(item),
            "remark": _quote_item_remark(item, preserve_existing=_preserve_quote_remark(window)),
            # Document creation consumes these completed popup rows. It must
            # not reprice them from a later catalogue or an older quote line.
            "attachment_source": "popup_v1",
            "attachments": deepcopy(item.get("attachments") or []),
        }
        for source, target in (
            ("total_cost", "quick_total_cost"),
            ("attachment_fee", "quick_attachment_fee"),
            ("base_price", "quick_base_price"),
        ):
            if quick.get(source) is not None:
                display[target] = _number(quick.get(source))
        item["quote_display"] = display
        preview = getattr(window, "scheme2_quote_preview", None) if items is None else None
        if isinstance(preview, QTableWidget) and preview.rowCount() >= 10 + len(exported):
            for column, field in ((5, "unit_price"), (6, "total")):
                cell = preview.item(9 + number, column)
                if cell is not None and cell.text().strip() and money(cell.text().replace(",", "")) != display[field]:
                    raise ValueError(f"第{number}行报价金额与界面不一致，请重新确认：{field}")
    return exported


def _call_core_confirm_and_export_with_snapshot(window, callback):
    """Feed the recovered V3 core the same rows that the operator can see.

    The packaged client loads ``main.raw``.  That older core builds its
    confirmation payload directly from ``self.draft_items`` and therefore
    does not know about ``quote_export_items_snapshot`` (the source
    ``main.py`` does).  Keep the replacement limited to the synchronous core
    call: the payload/worker receives the frozen list, while the live draft
    is restored before any asynchronous response or UI refresh can run.
    """

    builder = getattr(window, "quote_export_items_snapshot", None)
    if not callable(builder):
        return callback()
    original_items = getattr(window, "draft_items", None)
    frozen_items = builder()
    if not isinstance(frozen_items, list):
        return callback()
    window.draft_items = frozen_items
    try:
        return callback()
    finally:
        window.draft_items = original_items


def _refresh_quote_page(window, document=None):
    preview = getattr(window, "scheme2_quote_preview", None)
    if isinstance(preview, QTableWidget):
        items = document['items'] if document is not None else getattr(window, "draft_items", [])
        company = document['customer'] if document is not None else window.scheme2_company.currentText() if hasattr(window, "scheme2_company") else ""
        order_number = document['scheme_no'] if document is not None else str(getattr(window, "_quote_scheme_id", "") or "") or (
            window.scheme2_order_number.text() if hasattr(window, "scheme2_order_number") else ""
        )
        quote_date = document['quote_date'] if document is not None else str(getattr(window, "_quote_scheme_quote_date", "") or date.today().isoformat())
        window._scheme2_refreshing_quote = True
        try:
            preview.clearSpans()
            preview.setRowCount(11 + len(items))
            meta = (
                (0, "报价单", order_number, "", ""), (1, "日期", quote_date, "", ""),
                (3, "买方", company, "卖方", "浙江京能电力设备有限公司"),
                (4, "地址", "", "地址", "杭州临安横畈工业功能区桑园路18号"),
                (5, "电话", "", "电话", "0571-88520091"),
                (6, "传真", "", "传真", "0571-88520077"), (7, "邮箱", "", "邮箱", ""),
            )
            for row in range(preview.rowCount()):
                for column in range(8):
                    cell = QTableWidgetItem("")
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    preview.setItem(row, column, cell)
            for row, left_label, left_value, right_label, right_value in meta:
                preview.item(row, 0).setText(left_label); preview.item(row, 1).setText(left_value)
                preview.item(row, 2).setText(right_label); preview.item(row, 3).setText(right_value)
                preview.setSpan(row, 3, 1, 5)
            if getattr(window, 'quote_management', None) is not None:
                preview.clearSpans()
                for row in (0,1,2):
                    for column in range(8): preview.item(row,column).setText('')
                preview.setSpan(0,0,3,3); preview.item(0,0).setText('报价单')
                preview.item(0,0).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                title_font = QFont(preview.font()); title_font.setPixelSize(23); title_font.setBold(True)
                preview.item(0,0).setFont(title_font)
                from quote_order_nature import label as nature_label
                for row,label,value in ((0,'编号',order_number),(1,'日期',quote_date),(2,'订单性质',nature_label(window))):
                    preview.item(row,3).setText(label); preview.item(row,4).setText(value); preview.setSpan(row,4,1,4)
                for row,left_label,left_value,right_label,right_value in meta:
                    if row < 3: continue
                    for column in range(8): preview.item(row,column).setText('')
                    preview.item(row,0).setText(left_label); preview.item(row,1).setText(left_value); preview.setSpan(row,1,1,3)
                    preview.item(row,4).setText(right_label); preview.item(row,5).setText(right_value); preview.setSpan(row,5,1,3)
                preview.setSpan(8,0,1,8)
            headings = ("序号", "名称", "规格型号(W*D*H)", "数量", "单位", "折后单价", "折后总价", "备注")
            for column, heading in enumerate(headings):
                preview.item(9, column).setText(heading)
                if getattr(window, 'quote_management', None) is not None:
                    preview.item(9,column).setBackground(QColor('#f3f6fa'))
                    preview.item(9,column).setForeground(QColor('#2463bd' if column in (1,5,7) else '#20344e'))
            total = 0.0
            for index, item in enumerate(items):
                row = 10 + index
                values = _row_values(item) if document is None else None
                amount = _number(values[16]) if values is not None else item['total']; total += amount
                remark = _quote_item_remark(item, preserve_existing=_preserve_quote_remark(window)) if document is None else item['remark']
                data = ((index + 1, values[1], values[3], values[11], item.get('unit', '件') if is_standalone(item) else "台", _money(values[15]), _money(amount), remark)
                        if document is None else (index+1,item['name'],item['specification'],item['quantity'],item['unit'],_money(item['unit_price']),_money(amount),remark))
                for column, value in enumerate(data):
                    preview.item(row, column).setText(str(value))
                if _quote_remark_readonly(window):
                    preview.item(row, 7).setToolTip("历史版本或他人报价仅可查看；本人正式报价请按现有流程创建修订后修改备注")
                if not getattr(window, "_quote_scheme_read_only", False):
                    preview.item(row, 1).setFlags(preview.item(row, 1).flags() | Qt.ItemFlag.ItemIsEditable)
                    preview.item(row, 5).setFlags(preview.item(row, 5).flags() | Qt.ItemFlag.ItemIsEditable)
                    if not getattr(window, "_qm_view_history", False) and not getattr(window, "_name_scope_foreign", False) and not getattr(window, "_scheme2_document_busy", False):
                        preview.item(row, 7).setFlags(preview.item(row, 7).flags() | Qt.ItemFlag.ItemIsEditable)
                        preview.item(row, 7).setToolTip("双击编辑整段备注，Ctrl+Enter 保存；人工修改后以手工内容为准")
                if document is None and not _preserve_quote_remark(window) and not item.get('quote_remark_manual'):
                    issues=configuration_remark_review_issues(item)
                    if issues:
                        from PySide6.QtWidgets import QStyle
                        cell=preview.item(row,7)
                        cell.setIcon(preview.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning))
                        review='需复核：'+'；'.join(issues)
                        cell.setToolTip(cell.toolTip()+'\n'+review)
                        cell.setData(Qt.ItemDataRole.AccessibleDescriptionRole,review)
            total_row = 10 + len(items)
            preview.item(total_row, 1).setText("合计")
            preview.item(total_row, 6).setText(_money(total))
            preview.resizeRowsToContents()
            if getattr(window, 'quote_management', None) is not None:
                for row in (0,1,2): preview.setRowHeight(row,32)
                preview.setRowHeight(8,20)
                for row in range(3,8): preview.setRowHeight(row,32)
                preview.setRowHeight(9,36)
            for row in range(10, 10 + len(items)):
                preview.setRowHeight(row, max(QUOTE_REMARK_MIN_ROW_HEIGHT, preview.rowHeight(row)))
        finally:
            window._scheme2_refreshing_quote = False
    from quote_order_nature import current as current_nature
    enabled = bool(getattr(window, "draft_items", [])) and not getattr(window, "_scheme2_document_busy", False) and current_nature(window) != 'UNCLASSIFIED'
    for button in (
        getattr(window, "scheme2_quote_print", None),
        getattr(window, "scheme2_quote_export", None),
    ):
        if isinstance(button, QPushButton):
            button.setEnabled(enabled)


def _new_quote_document_table():
    """Shared visible document geometry for workspaces and received formal versions."""
    preview = QTableWidget(0, 8)
    preview.setObjectName("scheme2QuotePreview")
    preview.horizontalHeader().hide(); preview.verticalHeader().hide()
    preview.setAlternatingRowColors(False); preview.setWordWrap(True)
    preview.setTextElideMode(Qt.TextElideMode.ElideNone)
    preview.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    for column,width in enumerate((58,145,180,72,58,105,115)): preview.setColumnWidth(column,width)
    preview.horizontalHeader().setSectionResizeMode(7,QHeaderView.ResizeMode.Stretch)
    remark_rows_timer = QTimer(preview)
    remark_rows_timer.setSingleShot(True)
    def resize_remark_rows():
        # Rewrap after the stretch column changes width, including when the
        # vertical scrollbar appears. Do not resize the quotation letterhead.
        for row in range(10, preview.rowCount()-1):
            preview.resizeRowToContents(row)
            preview.setRowHeight(row, max(QUOTE_REMARK_MIN_ROW_HEIGHT, preview.rowHeight(row)))
    remark_rows_timer.timeout.connect(resize_remark_rows)
    preview.horizontalHeader().sectionResized.connect(
        lambda column, _old, _new: remark_rows_timer.start(0) if column == 7 else None)
    return preview


def _build_quote_page(window):
    page = QWidget()
    page.setObjectName("scheme2QuotePage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(10)
    header = QHBoxLayout()
    title = QLabel("报价单")
    title.setObjectName("scheme2PageTitle")
    header.addWidget(title)
    header.addStretch(1)
    company_field = _inline_field("客户", _build_quote_company_selector(window))
    company_field.setObjectName("scheme2QuoteCompanyField")
    company_field.setFixedWidth(QUOTE_COMPANY_FIELD_WIDTH)
    print_button = QPushButton("打印")
    print_button.setObjectName("scheme2PrimaryGhost")
    export_button = QPushButton("导出报价单")
    export_button.setObjectName("scheme2PrimaryAction")
    header.addWidget(company_field)
    header.addWidget(print_button)
    header.addWidget(export_button)
    layout.addLayout(header)
    preview = _new_quote_document_table()
    preview.setItemDelegateForColumn(7, _QuoteRemarkDelegate(preview))
    layout.addWidget(preview, 1)
    print_button.clicked.connect(lambda: _print_quote(window))
    export_button.clicked.connect(lambda: window.confirm_and_export())
    preview.cellChanged.connect(lambda row, column: _quote_cell_changed(window, row, column))
    window.scheme2_company.currentTextChanged.connect(lambda _text: _refresh_quote_page(window))
    window.scheme2_quote_page = page
    window.scheme2_quote_preview = preview
    window.scheme2_quote_company_field = company_field
    window.scheme2_quote_print = print_button
    window.scheme2_quote_export = export_button
    _install_export_busy_feedback(window, export_button)
    _refresh_quote_page(window)
    return page


def _tax_detail_row(formula):
    return dict(category='tax_cost', type='税费', name='税费', spec='本行单台／单套',
                formula=f"({_money(formula.get('tax_cost_base'))}) × 0.15 = {_money(formula.get('tax_cost'))} 元",
                quantity=1, unit='项', unit_price=formula['tax_cost'], base_amount=formula['tax_cost'], factor=1,
                note='报价－材料－辅材－附件－成本运费－喷涂；计入成本及净利率，不扣毛利率', derived_cost=True, _scheme2_version=3)


def _detail_rows(item, *, preserve_existing=False):
    if not preserve_existing:_recalculate_item_management(item)
    allocation=(_formula(item).get('cost_allocation') or {})
    existing = item.get("cost_detail_rows")
    if isinstance(existing, list) and existing and all(row.get("_scheme2_version") == 3 for row in existing if isinstance(row, dict)) and (
            not allocation or any(row.get('attachment_cost_source') for row in existing)):
        return existing
    formula = _formula(item)
    rows = []

    def add_row(**values):
        values.setdefault("factor", 1.0)
        values["_scheme2_version"] = 3
        rows.append(values)

    ganged_costs = [
        child for child in formula.get("ganged_cabinet_costs", []) or []
        if isinstance(child, dict) and isinstance(child.get("formula_cost"), dict)
    ]
    if ganged_costs:
        for position, child in enumerate(ganged_costs, start=1):
            cabinet_index = int(_number(child.get("cabinet_index"), position))
            specification = str(child.get("model_code") or "").strip()
            child_item = {"formula": deepcopy(child["formula_cost"])}
            for child_row in _detail_rows(child_item):
                # Attachments are priced once for the complete ganged cabinet,
                # never once per split child cabinet.
                if child_row.get("category") in ("attachment_fee", "management_fee", "tax_cost"):
                    continue
                row = deepcopy(child_row)
                row["type"] = f"柜体{cabinet_index}\n{row.get('type', '')}"
                if specification:
                    detail_spec = str(row.get("spec") or "").strip()
                    row["spec"] = (
                        f"{specification}\n{detail_spec}"
                        if detail_spec else specification
                    )
                row["ganged_cabinet_index"] = cabinet_index
                row["ganged_cabinet_specification"] = specification
                row["_scheme2_version"] = 3
                rows.append(row)

        if has_manufacturing_cost(item):
            amount=_number(formula.get('manufacturing_cost'))
            add_row(category='manufacturing_cost',type='制造成本',name='整套并柜制造成本',spec='本行单套报价×4%',
                    formula=f"{_money(formula.get('manufacturing_quote_unit_price'))} × 0.04 = {_money(amount)} 元",
                    quantity=1,unit='套',unit_price=amount,base_amount=amount,note='不计入管理费基数',derived_cost=True)
        attachment = _number(formula.get("attachment_fee"))
        if attachment:
            add_row(
                category="attachment_fee", type="并柜附件", name="整套并柜附件成本",
                spec="整套并柜", formula="并柜附件报价快照汇总",
                quantity=1, unit="项", unit_price=attachment,
                base_amount=attachment, note="附件仅计入整套并柜一次",
            )
        management = _number(formula.get("management_fee"))
        base = _number(formula.get("management_fee_base"))
        rate=.05 if has_manufacturing_cost(item) else .06
        add_row(category="management_fee", type="管理费用", name="整套并柜管理费用",
                spec="本行单套报价的5%" if has_manufacturing_cost(item) else "整套材料＋辅材＋柜体人工＋附件＋喷涂＋运费的 6%",
                formula=f"{_money(base)} × {rate:g} = {_money(management)} 元",
                derived_cost=has_manufacturing_cost(item),
                quantity=1, unit="项", unit_price=management, base_amount=management,
                note="按整套成本计费一次；不重复汇总子柜管理费")
        if has_tax_cost(item) and formula.get("tax_cost") is not None:
            rows.append(_tax_detail_row(formula))
        if allocation:
            rows=merge_attachment_details(rows,allocation)
        item["cost_detail_rows"] = rows
        return rows

    for detail in formula.get("cabinet_material_part_details", []) or []:
        if not isinstance(detail, dict):
            continue
        area = _number(detail.get("area_m2"))
        waste = _number(detail.get("waste_factor"), 1)
        thickness = _number(detail.get("sheet_thickness_mm"))
        density = _number(detail.get("density_g_cm3"))
        add_row(
            category="material_cost", type="材料成本", name=detail.get("part_name", "材料"),
            spec=f"{detail.get('material_code', '')} / {detail.get('sheet_thickness_mm', '')} mm",
            formula=f"面积 {area:,.6f} m² × 系数 {waste:g} × 壁厚 {thickness:g} mm × 密度 {density:g}",
            quantity=detail.get("billable_weight_kg", 0),
            unit="kg", unit_price=detail.get("material_unit_price", 0),
            base_amount=detail.get("material_cost", 0),
            note="材料公式（面积×厚度×密度×废料系数）",
        )
    if not any(row.get("category") == "material_cost" for row in rows):
        amount = _number(formula.get("material_cost"))
        add_row(category="material_cost", type="材料成本", name="材料成本", spec="报价快照汇总",
                formula="现有报价结果", quantity=1, unit="项", unit_price=amount,
                base_amount=amount, note="")

    auxiliary_lines = [line for line in formula.get("cabinet_auxiliary_lines", []) or [] if isinstance(line, dict)]
    for line in auxiliary_lines:
        quantity = _number(line.get("internal_quantity"))
        unit = str(line.get("unit") or "件")
        unit_price = _number(line.get("unit_price"))
        amount = _number(line.get("line_total"), _number(line.get("base_cost")) + _number(line.get("spray_cost")))
        spec = " / ".join(filter(None, (
            str(line.get("spec_model") or "").strip(),
            str(line.get("material_name") or "").strip(),
        )))
        add_row(
            category="auxiliary_cost", type="辅材成本", name=line.get("item_name", "辅材"), spec=spec,
            formula=f"{quantity:g} {unit} × {unit_price:,.4f} 元/{unit} = {_money(amount)} 元",
            quantity=quantity, unit=unit, unit_price=unit_price, base_amount=amount,
            note=str(line.get("notes") or ""),
        )
    if not auxiliary_lines:
        amount = _number(formula.get("auxiliary_cost"))
        add_row(category="auxiliary_cost", type="辅材成本", name="辅材成本", spec="报价快照汇总",
                formula="现有报价结果", quantity=1, unit="项", unit_price=amount,
                base_amount=amount, note="")

    if _number(formula.get("labor_cost")) or formula.get("labor_source_formula"):
        labor = _number(formula.get("labor_cost"))
        add_row(
            category="labor_cost", type="人工成本", name="柜体人工成本",
            spec=str(formula.get("labor_method") or "人工成本"),
            formula=str(formula.get("labor_source_formula") or "人工成本计算结果"),
            quantity=1, unit="项", unit_price=labor, base_amount=labor,
            note="人工公式计算结果",
        )
    else:
        amount = _number(formula.get("labor_cost"))
        add_row(category="labor_cost", type="人工成本", name="人工成本", spec="报价快照汇总",
                formula="现有报价结果", quantity=1, unit="项", unit_price=amount,
                base_amount=amount, note="")

    attachment = _number(formula.get("attachment_fee"))
    add_row(category="attachment_fee", type="附件成本", name="附件成本", spec="报价快照汇总",
            formula="现有报价结果", quantity=1, unit="项", unit_price=attachment,
            base_amount=attachment, note="")

    for detail in formula.get("cabinet_spray_part_details", []) or []:
        if not isinstance(detail, dict):
            continue
        area = _number(detail.get("total_area_m2"))
        unit_price = _number(formula.get("spray_unit_price"))
        add_row(
            category="spray_cost", type="喷涂费用", name=detail.get("part_name", "喷涂"),
            spec=str(formula.get("coating_type") or ""),
            formula=f"面积 {area:,.6f} m² × {unit_price:,.4f} 元/m²",
            quantity=area, unit="㎡", unit_price=unit_price,
            base_amount=area * unit_price,
            note="喷塑公式（表面积×单价）",
        )
    if not any(row.get("category") == "spray_cost" for row in rows):
        amount = _number(formula.get("spray_cost"))
        add_row(category="spray_cost", type="喷涂费用", name="喷涂费用", spec="报价快照汇总",
                formula="现有报价结果", quantity=1, unit="项", unit_price=amount,
                base_amount=amount, note="")

    if has_manufacturing_cost(item):
        amount=_number(formula.get('manufacturing_cost'))
        add_row(category='manufacturing_cost',type='制造成本',name='制造成本',spec='本行单台／单套报价×4%',
                formula=f"{_money(formula.get('manufacturing_quote_unit_price'))} × 0.04 = {_money(amount)} 元",
                quantity=1,unit=item.get('unit') or '台',unit_price=amount,base_amount=amount,
                note='计入生产成本，不计入管理费基数',derived_cost=True)
    management = _number(formula.get("management_fee"))
    if management or formula.get("management_fee_rate") is not None:
        rate = .05 if has_manufacturing_cost(item) else .06
        base = _number(formula.get("management_fee_base"))
        terms = [_number(formula.get(key)) for key in
                 ("material_cost", "auxiliary_cost", "labor_cost", "attachment_fee", "spray_cost")]
        terms.append(_number(item.get("freight_fee", item.get("freight", 0))))
        complete = all(formula.get(key) is not None for key in
                       ("material_cost", "auxiliary_cost", "labor_cost", "attachment_fee", "spray_cost"))
        expression = _money(base) if has_manufacturing_cost(item) else f"({' + '.join(_money(value) for value in terms)})" if complete else _money(base)
        add_row(
            category="management_fee", type="管理费用", name="管理费用",
            derived_cost=has_manufacturing_cost(item),
            spec="本行单台／单套报价的5%" if has_manufacturing_cost(item) else "材料＋辅材＋柜体人工＋附件＋喷涂＋运费的 6%",
            formula=f"{expression} × {rate:g} = {_money(management)} 元",
            quantity=1, unit="项", unit_price=management, base_amount=management,
            note=("与制造成本分别按报价计算，不互相叠加" if has_manufacturing_cost(item) else f"计费基数 {_money(base)} 元；管理费本身不参与基数") + ("" if complete else "；成本分项缺失，须重新计算整柜"),
        )
    else:
        add_row(category="management_fee", type="管理费用", name="管理费用", spec="报价快照汇总",
                formula="现有报价结果", quantity=1, unit="项", unit_price=management,
                base_amount=management, note="")
    if has_tax_cost(item) and formula.get("tax_cost") is not None:
        rows.append(_tax_detail_row(formula))
    if allocation:
        rows=merge_attachment_details(rows,allocation)
    item["cost_detail_rows"] = rows
    return rows


def _cost_detail_export_snapshot(window):
    """Freeze the rendered table, including off-screen rows and live factors."""
    table = window.scheme2_detail_table
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            widget = table.cellWidget(row, column)
            if isinstance(widget, QDoubleSpinBox) and widget.lineEdit().isModified():
                widget.interpretText()
    header = table.horizontalHeader()
    columns = [header.logicalIndex(index) for index in range(table.columnCount())]
    return {
        "title": "成本明细",
        "meta": window.scheme2_detail_meta.text(),
        "headers": [table.horizontalHeaderItem(column).text() for column in columns],
        "numeric_columns": [index for index, column in enumerate(columns) if column in (4, 6, 7, 8, 9)],
        "unit_column": columns.index(5),
        "widths": [max(8, min(80, round(max(table.columnWidth(column),
                    DETAIL_COLUMN_WIDTHS[column] * max(.1, getattr(window, "_scheme2_scale", 1))) /
                    max(1, table.fontMetrics().averageCharWidth()), 2))) for column in columns],
        "rows": [[table.cellWidget(row, column).text()
                  if isinstance(table.cellWidget(row, column), QDoubleSpinBox)
                  else table.item(row, column).text() if table.item(row, column) is not None else ""
                  for column in columns] for row in range(table.rowCount())],
    }


def _export_cost_detail(window):
    item = getattr(window, "_scheme2_detail_item", None)
    table = window.scheme2_detail_table
    if not isinstance(item, dict) or not table.rowCount():
        QMessageBox.warning(window, "导出成本明细", "请先打开需要导出的成本明细。")
        return
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(item.get("name") or "未命名"))[:80].strip(" .") or "未命名"
    directory = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    filename, _ = QFileDialog.getSaveFileName(window, "导出成本明细", str(Path(directory) / f"成本明细_{name}.xlsx"),
                                            "Excel 工作簿 (*.xlsx)")
    if not filename:
        return
    target = Path(filename)
    if target.suffix.lower() != ".xlsx":
        target = Path(str(target) + ".xlsx")
        if target.exists() and QMessageBox.question(window, "覆盖文件", f"文件已存在，是否覆盖？\n{target}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
    button = window.scheme2_detail_export
    button.setEnabled(False)
    try:
        snapshot = _cost_detail_export_snapshot(window)
        write_cost_detail_xlsx(target, snapshot)
    except Exception as exc:
        LOGGER.exception("Cost detail Excel export failed")
        QMessageBox.warning(window, "成本明细导出失败", f"未能保存 Excel 文件，请检查保存位置，并关闭正在打开的同名文件后重试。\n{exc}")
    else:
        QMessageBox.information(window, "导出完成", f"成本明细已导出：\n{target}")
    finally:
        button.setEnabled(isinstance(getattr(window, "_scheme2_detail_item", None), dict) and bool(table.rowCount()))


def _build_detail_page(window):
    page = QWidget()
    page.setObjectName("scheme2DetailPage")
    page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    header = QHBoxLayout()
    back = QPushButton("‹ 返回成本计算")
    back.setObjectName("scheme2PrimaryGhost")
    title = QLabel("成本明细")
    title.setObjectName("scheme2PageTitle")
    header.addWidget(back)
    header.addWidget(title)
    header.addStretch(1)
    meta = QLabel()
    meta.setObjectName("scheme2DetailMeta")
    meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    header.addWidget(meta, 1)
    export = QPushButton("导出 Excel")
    export.setObjectName("scheme2PrimaryGhost")
    export.setAccessibleName("导出当前成本明细为 Excel")
    export.setToolTip("导出当前产品的全部成本明细、系数及合计，与当前表格一致")
    export.setAutoDefault(False)
    export.setEnabled(False)
    export.clicked.connect(lambda: _export_cost_detail(window))
    header.addWidget(export)
    layout.addLayout(header)
    table = QTableWidget(0, 11)
    table.setObjectName("scheme2DetailTable")
    table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    table.setHorizontalHeaderLabels((
        "成本\n类型", "明细项目", "规格/说明", "计算公式\n计算结果", "最终衡\n量", "单\n位",
        "单价\n（元）", "本项金额\n（元）", "系数", "行金额\n（元）", "备注",
    ))
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
    table.horizontalHeader().setMinimumHeight(44)
    table.horizontalHeader().setStretchLastSection(True)
    for column, width in enumerate(DETAIL_COLUMN_WIDTHS):
        table.setColumnWidth(column, width)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(46)
    table.setAlternatingRowColors(True)
    table.setWordWrap(True)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    layout.addWidget(table, 1)
    window.scheme2_detail_page = page
    window.scheme2_detail_table = table
    window.scheme2_detail_meta = meta
    window.scheme2_detail_export = export

    def close_detail():
        item = getattr(window, "_scheme2_detail_item", None)
        if isinstance(item, dict) and not _quote_remark_readonly(window):
            totals = {}
            for row in item.get("cost_detail_rows", []):
                if row.get('attachment_cost_source') or row.get('derived_cost'):continue
                key = row.get("category")
                totals[key] = totals.get(key, 0.0) + _number(row.get("base_amount")) * _number(row.get("factor", 1), 1)
            for key, value in totals.items():
                _replace_component(item, key, value)
        window._scheme2_detail_item = None
        export.setEnabled(False)
        window.stack.setCurrentIndex(COST_ROUTE)
        window.refresh_summary()
        _apply_responsive(window)

    back.clicked.connect(close_detail)
    window.scheme2_close_detail = close_detail
    return page


def _show_detail(window, item):
    window._scheme2_detail_item = item
    table = window.scheme2_detail_table
    _repair_missing_material_prices(item, getattr(window, "scheme2_defaults", None))
    rows = _detail_rows(item,preserve_existing=_quote_remark_readonly(window))
    summary_index = len(rows)
    table.setRowCount(len(rows) + 1)
    meta = getattr(window, "scheme2_detail_meta", None)
    if isinstance(meta, QLabel):
        name = str(item.get("name") or item.get("model_code") or "未命名")
        product = _cost_product(item)
        specification = str(item.get("specification") or "—")
        meta.setText(f"名称 {name} · 产品 {product} · 规格 {specification}")
        meta.setToolTip(meta.text())

    def rendered_total():
        return sum(
            _number(detail.get("base_amount")) * _number(detail.get("factor", 1), 1)
            for detail in rows
        )

    def refresh_summary_total():
        total = rendered_total()
        for column in (6, 7, 9):
            cell = table.item(summary_index, column)
            if cell is not None:
                cell.setText(_money(total))

    for row_index, detail in enumerate(rows):
        amount = _number(detail.get("base_amount"))
        factor = _number(detail.get("factor", 1), 1)
        values = (
            detail.get("type", ""), detail.get("name", ""), detail.get("spec", ""), detail.get("formula", ""),
            f"{_number(detail.get('quantity')):,.4f}".rstrip("0").rstrip("."), detail.get("unit", ""),
            _money(detail.get("unit_price")), _money(amount), "", _money(amount * factor), detail.get("note", ""),
        )
        for column, value in enumerate(values):
            if column == 8:
                if detail.get('attachment_cost_source') or detail.get('derived_cost') or (has_manufacturing_cost(item) and detail.get('category')=='management_fee') or _quote_remark_readonly(window):
                    cell=QTableWidgetItem(f'{factor:.4f}')
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    cell.setToolTip(('税费按已确认公式的15%自动计算，不可修改系数。' if detail.get('category') == 'tax_cost' else '管理费用随报价按5%自动计算，不可修改系数。' if detail.get('category') == 'management_fee' else '制造成本随报价按4%自动计算，不可修改系数。') if detail.get('derived_cost') else '已保存成本系数；附件成本请在附件设置中修改后重新计算。')
                    table.setItem(row_index,column,cell)
                    continue
                spin = _SchemePencilSpinBox(2)
                spin.setObjectName("scheme2DetailFactor")
                spin.setRange(0, 10)
                spin.setDecimals(4)
                spin.setSingleStep(.01)
                spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
                spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
                spin.setValue(factor)
                spin.setEnabled(not detail.get('attachment_cost_source') and not _quote_remark_readonly(window))
                if detail.get('attachment_cost_source'):
                    spin.setToolTip('附件成本来自已选附件的保存分项；请在附件设置中修改后重新计算。')

                def update_factor(value, r=row_index, d=detail):
                    d["factor"] = value
                    table.item(r, 9).setText(_money(_number(d.get("base_amount")) * value))
                    refresh_summary_total()

                spin.valueChanged.connect(update_factor)
                table.setCellWidget(row_index, column, spin)
            else:
                cell = QTableWidgetItem(str(value))
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                cell.setToolTip(str(value))
                if column in (4, 6, 7, 9):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                elif column == 5:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(row_index, column, cell)
        table.setRowHeight(row_index, 46)

    total = rendered_total()
    summary_values = (
        "成型件成本", "合计成本", "折算 1.00 台", "材料+人工+喷塑等逐项汇总",
        "1.0000", "台", _money(total), _money(total), "1.0000", _money(total), "汇总行",
    )
    for column, value in enumerate(summary_values):
        cell = QTableWidgetItem(str(value))
        cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
        font = cell.font()
        font.setBold(True)
        cell.setFont(font)
        if column in (4, 6, 7, 8, 9):
            cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif column == 5:
            cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        table.setItem(summary_index, column, cell)
    table.setRowHeight(summary_index, 46)
    window.scheme2_detail_export.setEnabled(True)
    window.stack.setCurrentIndex(DETAIL_ROUTE)
    _apply_responsive(window)
    _schedule_order_workspace_save(window)


class _MultilineComboPaintFilter(QObject):
    @staticmethod
    def _lines(text, metrics, width):
        lines = []
        current = ""
        for character in text:
            candidate = current + character
            if current and metrics.horizontalAdvance(candidate) > width:
                lines.append(current)
                current = character
            else:
                current = candidate
        if current or not lines:
            lines.append(current)
        return lines

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.Paint or not isinstance(watched, QComboBox):
            return super().eventFilter(watched, event)
        # Editable combo boxes already paint their line editor. Drawing the
        # combo text again after focus leaves produces two overlapping names.
        if watched.isEditable():
            return super().eventFilter(watched, event)
        option = QStyleOptionComboBox()
        watched.initStyleOption(option)
        option.currentText = ""
        painter = QPainter(watched)
        style = watched.style()
        style.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option, painter, watched)
        text_rect = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            watched,
        ).adjusted(5, 4, -2, -4)
        painter.setPen(option.palette.text().color())
        font = watched.font()
        while True:
            metrics = QFontMetrics(font)
            lines = self._lines(watched.currentText(), metrics, text_rect.width())
            if len(lines) * metrics.lineSpacing() <= text_rect.height() or font.pointSizeF() <= 7:
                break
            font.setPointSizeF(font.pointSizeF() - .5)
        painter.setFont(font)
        line_height = metrics.lineSpacing()
        y = text_rect.top() + max(0, (text_rect.height() - len(lines) * line_height) // 2)
        for line in lines:
            painter.drawText(
                text_rect.left(), y, text_rect.width(), line_height,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                line,
            )
            y += line_height
        return True


class _SchemeConfirmDialog(QDialog):
    def __init__(self, parent, title, message, accept_text, reject_text="继续编辑"):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("scheme2ConfirmDialog")
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if parent is not None:
            self.resize(parent.size())
            self.move(parent.mapToGlobal(QPoint(0, 0)))

        overlay = QVBoxLayout(self)
        overlay.setContentsMargins(0, 0, 0, 0)
        shell = QFrame()
        shell.setObjectName("scheme2ConfirmShell")
        shell.setFixedWidth(386)
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 14)
        shell_layout.setSpacing(0)

        title_bar = QFrame()
        title_bar.setObjectName("scheme2ConfirmTitleBar")
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(14, 0, 8, 0)
        title_label = QLabel(title)
        title_label.setObjectName("scheme2ConfirmTitle")
        close_button = QToolButton()
        close_button.setObjectName("scheme2ConfirmClose")
        close_button.setText("×")
        close_button.setFixedSize(28, 28)
        close_button.clicked.connect(self.reject)
        title_layout.addWidget(title_label)
        title_layout.addStretch(1)
        title_layout.addWidget(close_button)
        shell_layout.addWidget(title_bar)

        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(16, 16, 16, 12)
        content_layout.setSpacing(14)
        icon = QLabel("⚠")
        icon.setObjectName("scheme2ConfirmWarningIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(34, 34)
        message_label = QLabel(message)
        message_label.setObjectName("scheme2ConfirmMessage")
        message_label.setWordWrap(True)
        content_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        content_layout.addWidget(message_label, 1)
        shell_layout.addWidget(content)

        actions = QHBoxLayout()
        actions.setContentsMargins(16, 0, 16, 0)
        actions.setSpacing(10)
        actions.addStretch(1)
        reject_button = QPushButton(reject_text)
        reject_button.setObjectName("scheme2ConfirmReject")
        accept_button = QPushButton(accept_text)
        accept_button.setObjectName("scheme2ConfirmDanger")
        for button in (reject_button, accept_button):
            button.setMinimumHeight(30)
            button.setAutoDefault(False)
            button.setDefault(False)
        reject_button.clicked.connect(self.reject)
        accept_button.clicked.connect(self.accept)
        actions.addWidget(reject_button)
        actions.addWidget(accept_button)
        shell_layout.addLayout(actions)

        overlay.addStretch(1)
        overlay.addWidget(shell, 0, Qt.AlignmentFlag.AlignCenter)
        overlay.addStretch(1)
        self.shell = shell
        self.reject_button = reject_button
        self.accept_button = accept_button


def _confirm_discard_unsaved(parent):
    dialog = _SchemeConfirmDialog(
        parent,
        "有未保存变更",
        "当前配置尚未加入报价清单，关闭后将丢失本次填写的内容。",
        "放弃更改并关闭",
    )
    return dialog.exec() == QDialog.DialogCode.Accepted


class _DropdownPopupStateFilter(QObject):
    def __init__(self, combo, shell):
        super().__init__(combo)
        self.combo = combo
        self.shell = shell

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            opened = event.type() == QEvent.Type.Show
            placeholder_value = self.combo.property("schemePlaceholderIndex")
            placeholder_index = int(placeholder_value) if placeholder_value is not None else -1
            if opened and placeholder_index >= 0 and hasattr(self.combo.view(), "setRowHidden"):
                self.combo.view().setRowHidden(placeholder_index, True)
            self.combo.setProperty("popupOpen", opened)
            self.shell.setProperty("popupOpen", opened)
            for widget in (self.combo, self.shell):
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
        return super().eventFilter(watched, event)


_CUSTOM_COMPANIES_KEY = "scheme2/custom_companies"


def _company_settings():
    return QSettings("AIQuoteDualSystem", "AIQuoteDualSystem")


def _saved_custom_companies():
    saved = _company_settings().value(_CUSTOM_COMPANIES_KEY, [])
    if isinstance(saved, str):
        saved = [saved]
    result = []
    for value in saved or []:
        name = str(value).strip()
        if name and name not in result:
            result.append(name)
    return result


def _restore_custom_companies(combo):
    if not isinstance(combo, QComboBox):
        return
    current = combo.currentText().strip()
    known = {combo.itemText(index).strip() for index in range(combo.count())}
    for name in _saved_custom_companies():
        if name not in known:
            combo.addItem(name, name)
            known.add(name)
    if current:
        combo.setEditText(current)


def _remember_custom_company(combo):
    name = combo.currentText().strip() if isinstance(combo, QComboBox) else ""
    if not name:
        return
    saved = _saved_custom_companies()
    if name not in saved:
        saved.append(name)
        settings = _company_settings()
        settings.setValue(_CUSTOM_COMPANIES_KEY, saved)
        settings.sync()
    if combo.findText(name, Qt.MatchFlag.MatchExactly) < 0:
        combo.addItem(name, name)
    combo.setEditText(name)


def _style_scheme_dropdown(combo, field, separator_index=-1):
    shell = field._scheme2_shell
    shell.setProperty("schemeDropdown", True)
    view = combo.view()
    view.setObjectName("scheme2OptionDropdown")
    view.setMouseTracking(True)
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    combo.setMaxVisibleItems(max(1, combo.count()))
    combo._scheme2_item_delegate = _SchemeComboItemDelegate(combo, separator_index)
    view.setItemDelegate(combo._scheme2_item_delegate)
    combo._scheme2_popup_filter = _DropdownPopupStateFilter(combo, shell)
    view.installEventFilter(combo._scheme2_popup_filter)


def _refresh_product_placeholder(combo):
    placeholder_value = combo.property("schemePlaceholderIndex")
    placeholder_index = int(placeholder_value) if placeholder_value is not None else -1
    combo.setProperty("placeholderActive", combo.currentIndex() == placeholder_index)
    combo.style().unpolish(combo)
    combo.style().polish(combo)
    combo.update()


def _build_quote_company_selector(window):
    """Create the quotation-page buyer selector independently of the cost page."""
    company = getattr(window, "base_company_combo", None) or window.findChild(QComboBox, "baseCompanyCombo")
    if company is None:
        company = QComboBox()
    company.setEditable(True)
    company.setMinimumWidth(0)
    company.setMaximumWidth(16777215)
    company.setProperty("scheme2Multiline", True)
    company.setFixedHeight(COMPANY_COMBO_HEIGHT)
    company.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    company.view().setObjectName("scheme2CompanyDropdown")
    company.view().setMinimumWidth(320)
    company.view().setWordWrap(True)
    company.view().setTextElideMode(Qt.TextElideMode.ElideNone)
    company.view().setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    company.view().setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    company.setMaxVisibleItems(8)
    company._scheme2_company_delegate = _SchemeComboItemDelegate(company)
    company.view().setItemDelegate(company._scheme2_company_delegate)
    company._scheme2_multiline_filter = _MultilineComboPaintFilter(company)
    company.installEventFilter(company._scheme2_multiline_filter)
    if company.lineEdit() is not None:
        editor = company.lineEdit()
        editor.setReadOnly(False)
        editor.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        editor.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        editor.setStyleSheet(
            "QLineEdit{background:transparent;border:0;color:#1C1C1E;}"
            "QLineEdit:focus{color:#1C1C1E;selection-color:#FFFFFF;selection-background-color:#2563EB;}"
        )
        editor.editingFinished.connect(lambda combo=company: _remember_custom_company(combo))
    _restore_custom_companies(company)
    company.setToolTip(company.currentText())
    company.currentTextChanged.connect(company.setToolTip)
    window.scheme2_company = company
    return company


def _cost_sidebar(window):
    bar = QFrame()
    bar.setObjectName("scheme2CostSidebar")
    bar.setFixedWidth(COST_SIDEBAR_WIDTH)
    layout = QVBoxLayout(bar)
    layout.setContentsMargins(8, 12, 8, 12)
    layout.setSpacing(7)
    heading = QLabel("修改系数")
    heading.setObjectName("scheme2SidebarTitle")
    layout.addWidget(heading)
    scroll = QScrollArea()
    scroll.setObjectName("scheme2CoefficientScroll")
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    fields = QWidget()
    fields_layout = QVBoxLayout(fields)
    fields_layout.setContentsMargins(0, 0, 0, 0)
    fields_layout.setSpacing(layout.spacing())
    scroll.setWidget(fields)
    layout.addWidget(scroll, 1)
    window.scheme2_cost_controls = {}
    window.scheme2_cost_fields = {}
    for key, label, default, decimals in COEFFICIENT_FIELDS:
        control = _sidebar_price_spin(default, decimals)
        if key in ("waste_factor", "labor_discount"):
            control.setRange(.01, 10)
            control.setDecimals(4)
        window.scheme2_cost_controls[key] = control
        field = _field(label, control)
        # A scroll area's viewport is narrower than its outer frame. Ignore
        # spinbox width hints so the right border and pencil remain inside it.
        control.setMinimumWidth(0)
        control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        field.findChild(QLabel, "scheme2FieldLabel").setWordWrap(True)
        window.scheme2_cost_fields[key] = field
        control.setAccessibleName(label)
        if key == "carbon_price":
            window.scheme2_material_price_label = field.findChild(QLabel, "scheme2FieldLabel")
        if key == "material_difference":
            window.scheme2_material_difference_field = field
            control.setToolTip("沿用原有规则：仅 SUS316 报价按计价材料重量计算材料差价")
        fields_layout.addWidget(field)
        control.editingFinished.connect(lambda k=key, c=control: _apply_cost_control(window, k, c.value()))
    fields_layout.addStretch(1)
    return bar


class _CostCoefficientDialog(QDialog):
    """Edit a copy of the current coefficients, committing only on confirmation."""

    def __init__(self, window):
        super().__init__(window, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("scheme2CoefficientDialog")
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(window.size())
        self.move(window.mapToGlobal(QPoint(0, 0)))
        self.controls = {}

        overlay = QVBoxLayout(self)
        overlay.setContentsMargins(18, 18, 18, 18)
        shell = QFrame()
        shell.setObjectName("scheme2CoefficientShell")
        shell.setFixedWidth(min(640, max(280, window.width() - 64)))
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("scheme2CoefficientHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 8, 10, 8)
        title = QLabel("修改系数")
        title.setObjectName("scheme2CoefficientTitle")
        close = QToolButton()
        close.setObjectName("scheme2CoefficientClose")
        close.setText("×")
        close.setAccessibleName("关闭修改系数")
        close.setFixedSize(28, 28)
        close.clicked.connect(self.reject)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(close)
        layout.addWidget(header)

        fields = QWidget()
        grid = QGridLayout(fields)
        grid.setContentsMargins(20, 18, 20, 18)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        columns = 4 if shell.width() >= 560 else 2
        item = _selected_item(window)
        fields_to_edit = (*COEFFICIENT_FIELDS, (THICKNESS_COEFFICIENT_KEY, "料厚补价系数", 10.0, 2))
        for index, (key, label, _default, decimals) in enumerate(fields_to_edit):
            if key == THICKNESS_COEFFICIENT_KEY:
                source = window.thickness_surcharge_coefficient_spin
                value = thickness_surcharge_coefficient(item) if item is not None else source.value()
            else:
                source = window.scheme2_cost_controls[key]
                value = source.value()
            control = _sidebar_price_spin(value, decimals)
            control.setObjectName("scheme2CoefficientInput")
            control.setRange(source.minimum(), source.maximum())
            control.setDecimals(source.decimals())
            control.setValue(value)
            control.setAccessibleName(label)
            if key == THICKNESS_COEFFICIENT_KEY:
                control.setToolTip(source.toolTip())
                control.setEnabled(source.isEnabled() if item is None else
                                   not is_standalone(item) and _number(item.get("cabinet_body_thickness_mm"), 1.5) > 1.5)
            self.controls[key] = control
            field = _field(label, control)
            field.findChild(QLabel, "scheme2FieldLabel").setWordWrap(True)
            grid.addWidget(field, index // columns, index % columns)
        layout.addWidget(fields)

        footer = QFrame()
        footer.setObjectName("scheme2CoefficientFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(16, 10, 16, 10)
        footer_layout.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("scheme2CoefficientCancel")
        confirm = QPushButton("确定")
        confirm.setObjectName("scheme2CoefficientConfirm")
        cancel.clicked.connect(self.reject)
        confirm.clicked.connect(self.accept)
        footer_layout.addWidget(cancel)
        footer_layout.addWidget(confirm)
        layout.addWidget(footer)
        overlay.addWidget(shell, 0, Qt.AlignmentFlag.AlignCenter)


def _show_cost_coefficients(window):
    if getattr(window, "_quote_scheme_read_only", False) or _received_cost_view(window):
        return
    # The cost page initially has no current row (the total row is also not
    # editable). Give this editor a visible quote target instead of silently
    # changing defaults that apply only to a future calculation.
    if _selected_item(window) is None and getattr(window, "draft_items", []):
        window.summary_table.selectRow(0)
    _sync_sidebar(window)
    item = _selected_item(window)
    source = window.thickness_surcharge_coefficient_spin
    old_coefficient = thickness_surcharge_coefficient(item) if item is not None else source.value()
    dialog = _CostCoefficientDialog(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    changes = [
        (key, control.value()) for key, control in dialog.controls.items()
        if key != THICKNESS_COEFFICIENT_KEY
        and not math.isclose(control.value(), window.scheme2_cost_controls[key].value(), abs_tol=1e-6)
    ]
    for key, value in changes:
        window.scheme2_cost_controls[key].setValue(value)
        _apply_cost_control(window, key, value)
    coefficient = dialog.controls[THICKNESS_COEFFICIENT_KEY]
    if coefficient.isEnabled() and not math.isclose(coefficient.value(), old_coefficient, abs_tol=1e-6):
        if item is None:
            source.setValue(coefficient.value())
            _set_dirty(window, True)
        else:
            item[THICKNESS_COEFFICIENT_KEY] = coefficient.value()
            window.refresh_summary()


def _apply_cost_control(window, key, value):
    item = _selected_item(window)
    if item is None:
        window.scheme2_defaults[key] = value
        hidden = {"waste_factor": "waste_factor_spin", "labor_discount": "labor_multiplier"}.get(key)
        control = getattr(window, hidden, None) if hidden else None
        if isinstance(control, QDoubleSpinBox):
            control.setValue(value)
        return
    state = migrate_material_prices(item.get("scheme2_cost_settings"), item.get("material_code"), window.scheme2_defaults)
    item["scheme2_cost_settings"] = state
    if key == "stainless_price":  # Compatibility with old saved editing commands.
        key = MATERIAL_PRICE_KEYS.get(str(item.get("material_code") or "").upper(), key)
    old = _number(state.get(key), window.scheme2_defaults.get(key, value))
    state[key] = value
    if is_standalone(item):
        from standalone_attachment import refresh_costs
        refresh_costs(window, item)
        return
    _apply_formula_cost_control(item, key, value, state, old)
    _recalculate_item_management(item)
    window.refresh_summary()


def _apply_formula_cost_control(item, key, value, state, old):
    """Adjust the editable ledger and its child explanations together."""
    formula = _formula(item)
    if key in ("waste_factor", "labor_discount", "surface_price"):
        for child in formula.get("ganged_cabinet_costs") or []:
            if not isinstance(child, dict) or not isinstance(child.get("formula_cost"), dict):
                continue
            saved = child.setdefault("scheme2_coefficient_state", {})
            child_item = {
                "formula": child["formula_cost"], "formula_base": child.get("formula_base") or {},
                "material_code": item.get("material_code"),
                "waste_factor": saved.get("waste_factor", item.get("waste_factor", old)),
                "labor_multiplier": saved.get("labor_discount", item.get("labor_multiplier", 1)),
                "scheme2_cost_bases": saved.setdefault("bases", {}),
            }
            _apply_formula_cost_control(child_item, key, value, state, saved.get(key, old))
            saved[key] = value
    if key == "waste_factor":
        base = _number(item.setdefault("scheme2_cost_bases", {}).setdefault("material_cost", formula.get("material_cost")))
        original = _number(item.setdefault("scheme2_cost_bases", {}).setdefault("waste_factor", item.get("waste_factor", old)), 1.2)
        item["waste_factor"] = value
        ratio = rescale_material_weight(formula, value, original)
        if not _reprice_material_details(item, state):
            _replace_component(item, "material_cost", base * ratio)
        item.pop("cost_detail_rows", None)
    elif key == "labor_discount":
        original = item.get("formula_base") or {}
        if original.get("labor_cost") is not None:
            base = _number(original["labor_cost"])
        else:
            # Portable/legacy rows may not carry formula_base. Retain the
            # undiscounted amount once, including an already adjusted row.
            bases = item.setdefault("scheme2_cost_bases", {})
            multiplier = max(.01, _number(item.get("labor_multiplier", old), 1))
            base = _number(bases.setdefault("labor_cost", _number(formula.get("labor_cost")) / multiplier))
        item["labor_multiplier"] = value
        _replace_component(item, "labor_cost", base * value)
    elif key in ("carbon_price", "galvanized_price", *MATERIAL_PRICE_KEYS.values()):
        if not _reprice_material_details(item, state):
            selected_key = MATERIAL_PRICE_KEYS.get(str(item.get("material_code") or "").upper(), "carbon_price")
            if key in (selected_key, "galvanized_price"):
                base_state = item.setdefault("scheme2_cost_bases", {})
                base = _number(base_state.setdefault("material_cost", formula.get("material_cost")))
                original_price = _number(base_state.setdefault(key, old), old)
                _replace_component(item, "material_cost", base * value / max(original_price, .01))
        item.pop("cost_detail_rows", None)
    elif key == "surface_price":
        if formula.get("product_area_m2") is not None:
            amount = _number(formula["product_area_m2"]) * value
        else:
            base_state = item.setdefault("scheme2_cost_bases", {})
            base = _number(base_state.setdefault("spray_cost", formula.get("spray_cost")))
            original_price = _number(base_state.setdefault(key, old), old)
            amount = base * value / max(original_price, .01)
        formula["spray_unit_price"] = value
        _replace_component(item, "spray_cost", amount)
    # Recalculation can produce the same total already set by _replace_component;
    # invalidate explanations independently of whether totals changed again.
    item.pop("cost_detail_rows", None)
    item.pop("quote_display", None)


def _build_cost_page(window):
    page = QWidget()
    page.setObjectName("scheme2CostPage")
    outer = QHBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    # Keep the existing controls as the calculation state bridge; the visible
    # editor is a modal, so the narrow coefficient rail no longer consumes
    # horizontal space beside the full-width table.
    sidebar = _cost_sidebar(window)
    outer.addWidget(sidebar)
    sidebar.hide()
    body = QFrame()
    body.setObjectName("scheme2CostBody")
    body_layout = QVBoxLayout(body)
    body_layout.setContentsMargins(14, 12, 14, 12)
    header = QHBoxLayout()
    title = QLabel("成本计算")
    title.setObjectName("scheme2PageTitle")
    header.addWidget(title)
    header.addStretch(1)
    edit_coefficients = QPushButton("修改系数")
    add_independent = QPushButton('＋ 新增独立附件')
    add_independent.setObjectName('scheme2PrimaryAction')
    add_independent.setAccessibleName('新增独立附件')
    from standalone_attachment_ui import open_picker
    add_independent.clicked.connect(lambda: open_picker(window))
    header.addWidget(add_independent)
    edit_coefficients.setObjectName("scheme2CostEditCoefficients")
    edit_coefficients.clicked.connect(lambda: _show_cost_coefficients(window))
    header.addWidget(edit_coefficients)
    body_layout.addLayout(header)
    compact = QFrame()
    compact.setObjectName("scheme2CompactCoefficients")
    compact_row = QHBoxLayout(compact)
    compact_row.setContentsMargins(8, 5, 8, 5)
    compact_row.addWidget(QLabel("修改系数"))
    compact_key = QComboBox()
    compact_value = _price_spin(1.0)
    for key, label, _default, _decimals in COEFFICIENT_FIELDS:
        compact_key.addItem(label, key)
    compact_row.addWidget(compact_key, 1)
    compact_row.addWidget(compact_value)
    compact.hide()
    body_layout.addWidget(compact)
    table = QTableWidget(0, len(HEADERS))
    table.setObjectName("summaryTable")
    table.setHorizontalHeader(_GroupedCostHeader(table))
    table.setItemDelegate(_CostCellDelegate(table))
    table.setHorizontalHeaderLabels([COST_COLUMN_LABELS.get(column, title) for column, title in enumerate(HEADERS)])
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    table.verticalHeader().hide()
    table.horizontalHeader().setMinimumSectionSize(66)
    for column, width in enumerate(COST_COLUMN_WIDTHS):
        table.setColumnWidth(column, width)
    window.summary_table = table
    body_layout.addWidget(table, 1)
    selection_detail = QFrame()
    selection_detail.setObjectName("scheme2CostSelectionDetail")
    detail_layout = QVBoxLayout(selection_detail)
    detail_layout.setContentsMargins(0, 0, 0, 0)
    detail_layout.setSpacing(0)
    detail_header = QFrame()
    detail_header.setObjectName("scheme2CostSelectionHeader")
    detail_header_layout = QHBoxLayout(detail_header)
    detail_header_layout.setContentsMargins(12, 6, 12, 6)
    detail_title = QLabel("所选条目明细")
    detail_title.setObjectName("scheme2CostSelectionTitle")
    detail_hint = QLabel("随选中行联动 · 缺失数据显示 —")
    detail_hint.setObjectName("scheme2CostSelectionContext")
    detail_hint.setWordWrap(True)
    detail_toggle = QPushButton("收起明细")
    detail_toggle.setObjectName("scheme2PrimaryGhost")
    detail_header_layout.addWidget(detail_title)
    detail_header_layout.addWidget(detail_hint)
    detail_header_layout.addStretch(1)
    detail_header_layout.addWidget(detail_toggle)
    detail_layout.addWidget(detail_header)
    detail_content = QWidget()
    detail_content_layout = QVBoxLayout(detail_content)
    detail_content_layout.setContentsMargins(0, 0, 0, 0)
    detail_content_layout.setSpacing(0)
    detail_layout.addWidget(detail_content)
    detail_context = QLabel()
    detail_context.setObjectName("scheme2CostSelectionContext")
    detail_context.setWordWrap(True)
    detail_context.hide()
    detail_issue = QLabel()
    detail_issue.setObjectName("scheme2CostSelectionContext")
    detail_issue.setTextFormat(Qt.TextFormat.PlainText)
    detail_issue.setWordWrap(True)
    detail_issue.hide()
    context_layout = QHBoxLayout()
    context_layout.setContentsMargins(COST_SELECTION_METRICS['inset'], 0, COST_SELECTION_METRICS['inset'], 0)
    context_layout.addWidget(detail_context)
    detail_content_layout.addLayout(context_layout)
    issue_layout = QHBoxLayout()
    issue_layout.setContentsMargins(COST_SELECTION_METRICS['inset'], 0, COST_SELECTION_METRICS['inset'], 0)
    issue_layout.addWidget(detail_issue)
    recover_cost = QPushButton('补齐成本')
    recover_cost.setObjectName('scheme2PrimaryGhost')
    recover_cost.setToolTip('补齐所选行的缺失尺寸并重新核算附件成本，现有报价和折扣保持不变。')
    recover_cost.hide()
    from cost_recovery import recover_selected
    recover_cost.clicked.connect(lambda: recover_selected(window))
    issue_layout.addWidget(recover_cost)
    detail_content_layout.addLayout(issue_layout)
    metrics = QWidget()
    metrics.setObjectName("scheme2CostSelectionMetrics")
    groups_layout = QGridLayout(metrics)
    inset = COST_SELECTION_METRICS['inset']
    groups_layout.setContentsMargins(inset, COST_SELECTION_METRICS['heading_gap'], inset, inset)
    groups_layout.setHorizontalSpacing(COST_SELECTION_METRICS['group_gap'])
    groups_layout.setVerticalSpacing(COST_SELECTION_METRICS['group_gap'])
    detail_values = {}
    detail_tiles = []
    detail_groups = []
    for title_text, columns in (("快速报价", COST_SELECTION_QUICK_COLUMNS), ("成本报价", COST_SELECTION_FORMULA_COLUMNS)):
        group = QWidget()
        group.setObjectName("scheme2CostSelectionGroup")
        group_layout = QVBoxLayout(group)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(COST_SELECTION_METRICS['heading_gap'])
        heading = QLabel(title_text)
        heading.setObjectName("scheme2CostSelectionQuickTitle" if title_text == "快速报价" else "scheme2CostSelectionFormulaTitle")
        group_layout.addWidget(heading)
        metric_grid = QGridLayout()
        metric_grid.setContentsMargins(0, 0, 0, 0)
        metric_grid.setHorizontalSpacing(COST_SELECTION_METRICS['column_gap'])
        metric_grid.setVerticalSpacing(COST_SELECTION_METRICS['row_gap'])
        group_tiles = []
        for index, column in enumerate(columns):
            tile = QFrame()
            tile.setObjectName("scheme2CostSelectionMetric")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(0, 0, 0, 0)
            tile_layout.setSpacing(COST_SELECTION_METRICS['label_gap'])
            caption = QLabel(COST_COLUMN_LABELS.get(column, HEADERS[column]))
            caption.setObjectName("scheme2CostSelectionMetricLabel")
            caption.setWordWrap(True)
            if column in (FIXED_QUOTE_COLUMN, DISCOUNTED_QUOTE_COLUMN):
                value = QPushButton("—")
                value.setObjectName("scheme2CostSelectionPriceLink")
                value.setEnabled(False)
                value.setAccessibleName(HEADERS[column] + "，查看类目明细")
                value.clicked.connect(lambda _checked=False, col=column: _cost_cell_clicked(window, _selected_row(window), col))
            else:
                value = QLabel("—")
                value.setObjectName("scheme2CostSelectionMetricValue")
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            tile_layout.addWidget(caption)
            tile_layout.addWidget(value)
            metric_grid.addWidget(tile, index // 4, index % 4, 1, 2 if column == 11 else 1)
            detail_values[column] = value
            detail_tiles.append(tile)
            group_tiles.append(tile)
        for column in range(4):
            metric_grid.setColumnStretch(column, 1)
        group_layout.addLayout(metric_grid)
        group_layout.addStretch(1)
        detail_groups.append((group, metric_grid, group_tiles))
    divider = QFrame()
    divider.setObjectName("scheme2CostSelectionDivider")
    divider.setFrameShape(QFrame.Shape.VLine)
    groups_layout.addWidget(detail_groups[0][0], 0, 0)
    groups_layout.addWidget(divider, 0, 1)
    groups_layout.addWidget(detail_groups[1][0], 0, 2)
    groups_layout.setColumnStretch(0, 1)
    groups_layout.setColumnStretch(2, 1)
    detail_content_layout.addWidget(metrics)
    body_layout.addWidget(selection_detail)
    empty = QLabel("在选型配置页点击加入报价清单后，柜型会出现在这里", table.viewport())
    empty.setObjectName("scheme2EmptyState")
    empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
    empty_layout = QVBoxLayout(table.viewport())
    empty_layout.setContentsMargins(0, 0, 0, 0)
    empty_layout.addWidget(empty)
    empty.hide()

    def toggle_selection_detail():
        expanded = detail_content.isHidden()
        detail_content.setVisible(expanded)
        detail_hint.setVisible(expanded)
        detail_toggle.setText("收起明细" if expanded else "展开明细")

    detail_toggle.clicked.connect(toggle_selection_detail)
    undo_bar = QFrame()
    undo_bar.setObjectName("scheme2UndoBar")
    undo_layout = QHBoxLayout(undo_bar)
    undo_layout.setContentsMargins(10, 4, 10, 4)
    undo_text = QLabel("已删除 1 行")
    undo = QPushButton("撤销")
    undo_layout.addWidget(undo_text)
    undo_layout.addStretch(1)
    undo_layout.addWidget(undo)
    undo_bar.hide()
    body_layout.addWidget(undo_bar)
    action_widget = QWidget()
    actions = QGridLayout(action_widget)
    actions.setContentsMargins(0, 0, 0, 0)
    delete = QPushButton("× 删除")
    up = QPushButton("↑ 上移")
    down = QPushButton("↓ 下移")
    duplicate = QPushButton("复制")
    duplicate.setToolTip("将所选行的全部信息复制到下一行")
    edit = QPushButton("编辑")
    back = QPushButton("返回")
    generate = QPushButton("生成报价单")
    secondary_size = delete.sizeHint()
    for button in (delete, up, down, duplicate, edit, back):
        # Reuse the option page's "导入图纸" visual role so every
        # interaction state continues to come from one shared QSS definition.
        button.setObjectName("scheme2PrimaryGhost")
        button.setFixedSize(secondary_size)
        button.setFixedHeight(SCHEME2_ACTION_BUTTON_MIN_HEIGHT)
    generate.setObjectName("scheme2PrimaryAction")
    action_buttons = (delete, up, down, duplicate, edit, back, generate)
    body_layout.addWidget(action_widget)
    outer.addWidget(body, 1)
    delete.clicked.connect(lambda: _delete_selected(window))
    up.clicked.connect(lambda: window.move_selected_item(-1))
    down.clicked.connect(lambda: window.move_selected_item(1))
    duplicate.clicked.connect(lambda: _duplicate_selected(window))
    edit.clicked.connect(lambda: _edit_selected(window))
    back.clicked.connect(lambda: window.quote_management.delivery.show_inbox()
                         if _received_cost_view(window) else window.show_section(OPTION_ROUTE))
    generate.clicked.connect(lambda: window._scheme2_document_controller.generate())
    undo.clicked.connect(lambda: _undo_delete(window))
    compact_key.currentIndexChanged.connect(lambda: _sync_compact_control(window))
    compact_value.editingFinished.connect(lambda: _apply_compact_control(window))
    table.cellChanged.connect(lambda row, column: _cost_cell_changed(window, row, column))
    table.cellClicked.connect(lambda row, column: _cost_cell_clicked(window, row, column))
    table.itemActivated.connect(lambda cell: _cost_cell_clicked(window, cell.row(), cell.column())
        if cell.column() in (FIXED_QUOTE_COLUMN, DISCOUNTED_QUOTE_COLUMN) else None)
    table.itemSelectionChanged.connect(lambda: (_sync_sidebar(window), _sync_cost_selection_detail(window)))
    window.scheme2_cost_page = page
    window.scheme2_cost_sidebar = page.findChild(QFrame, "scheme2CostSidebar")
    window.scheme2_cost_edit_coefficients = edit_coefficients
    window.scheme2_cost_add_independent = add_independent
    window.scheme2_cost_selection_detail = selection_detail
    window.scheme2_cost_selection_context = detail_context
    window.scheme2_cost_selection_issue = detail_issue
    window.scheme2_cost_recover = recover_cost
    window.scheme2_cost_selection_values = detail_values
    window.scheme2_cost_selection_tiles = detail_tiles
    window.scheme2_cost_selection_grid = groups_layout
    window.scheme2_cost_selection_groups = detail_groups
    window.scheme2_cost_selection_divider = divider
    window.scheme2_compact_coefficients = compact
    window.scheme2_compact_key = compact_key
    window.scheme2_compact_value = compact_value
    window.scheme2_cost_empty = empty
    window.scheme2_cost_generate = generate
    window.scheme2_cost_return = back
    window.scheme2_cost_undo = undo_bar
    window.scheme2_undo_timer = QTimer(window)
    window.scheme2_undo_timer.setSingleShot(True)
    window.scheme2_undo_timer.timeout.connect(undo_bar.hide)
    window.scheme2_cost_action_grid = actions
    window.scheme2_cost_action_buttons = action_buttons
    _layout_cost_actions(window, False)
    window._scheme2_full_columns = True
    window._scheme2_deleted = None
    _set_cost_column_mode(window, True)
    return page


def _install_export_busy_feedback(window, export_button):
    """Mirror the legacy exporter state onto the visible scheme-2 action."""

    original = getattr(window, "set_export_busy", None)
    if not callable(original) or getattr(window, "_scheme2_export_busy_installed", False):
        return

    def set_export_busy_with_visible_feedback(self, busy, message=""):
        original(bool(busy), message)
        export_button.setText("正在导出…" if busy else "导出报价单")
        export_button.setEnabled(False if busy else bool(getattr(self, "draft_items", [])))
        export_button.setToolTip(message or "")

    window.set_export_busy = MethodType(set_export_busy_with_visible_feedback, window)
    window._scheme2_export_busy_installed = True


def _set_cost_column_mode(window, full):
    """Arrange the cost table, retaining logical columns for the stored cost snapshot."""
    window._scheme2_full_columns = True
    for column in range(len(HEADERS)):
        window.summary_table.setColumnHidden(column, column == ATTACHMENT_FACE_PRICE_COLUMN)
    header = window.summary_table.horizontalHeader()
    for visual, column in enumerate(COST_VISUAL_ORDER):
        header.moveSection(header.visualIndex(column), visual)
    items = getattr(window, "draft_items", [])
    window.summary_table.setColumnHidden(
        MATERIAL_DIFFERENCE_COLUMN,
        not any(str(item.get("material_code") or "").strip().upper() == "SUS316" for item in items),
    )


def _sync_compact_control(window):
    key = window.scheme2_compact_key.currentData()
    source = window.scheme2_cost_controls.get(key)
    if source is None:
        return
    with QSignalBlocker(window.scheme2_compact_value):
        window.scheme2_compact_value.setDecimals(source.decimals())
        window.scheme2_compact_value.setRange(source.minimum(), source.maximum())
        window.scheme2_compact_value.setValue(source.value())


def _apply_compact_control(window):
    key = window.scheme2_compact_key.currentData()
    value = window.scheme2_compact_value.value()
    source = window.scheme2_cost_controls.get(key)
    if source is not None:
        source.setValue(value)
    _apply_cost_control(window, key, value)


def _delete_selected(window):
    if getattr(window, "_quote_scheme_read_only", False):
        return
    row = _selected_row(window)
    items = getattr(window, "draft_items", [])
    if not 0 <= row < len(items):
        return
    window._scheme2_deleted = (row, items.pop(row))
    window.refresh_summary()
    window.scheme2_cost_undo.show()
    window.scheme2_undo_timer.start(5000)


def _undo_delete(window):
    if _received_cost_view(window): return
    deleted = getattr(window, "_scheme2_deleted", None)
    if deleted is None:
        return
    row, item = deleted
    window.draft_items.insert(min(row, len(window.draft_items)), item)
    window._scheme2_deleted = None
    window.scheme2_undo_timer.stop()
    window.scheme2_cost_undo.hide()
    window.refresh_summary()
    window.summary_table.selectRow(min(row, len(window.draft_items) - 1))


def _duplicate_selected(window):
    if getattr(window, "_quote_scheme_read_only", False):
        return
    row = _selected_row(window)
    items = getattr(window, "draft_items", [])
    if not 0 <= row < len(items):
        return
    item = deepcopy(items[row])
    item['attachment_selection_mode'] = 'manual_names'
    drawing_refs = getattr(window, "_draft_drawing_refs", {})
    if id(items[row]) in drawing_refs:
        drawing_refs[id(item)] = deepcopy(drawing_refs[id(items[row])])
    items.insert(row + 1, item)
    window.refresh_summary()
    window.summary_table.selectRow(row + 1)


def _layout_cost_actions(window, compact):
    grid = window.scheme2_cost_action_grid
    buttons = window.scheme2_cost_action_buttons
    while grid.count():
        grid.takeAt(0)
    for column in range(grid.columnCount()):
        grid.setColumnStretch(column, 0)
    generate_docked = (
        len(buttons) >= 2
        and getattr(window, "scheme2_action_dock", None) is not None
        and buttons[-1].parentWidget() is window.scheme2_action_dock
    )
    primary_buttons = buttons[:-2]
    if generate_docked:
        # The fixed action row owns “生成报价单”; keep the other cost-page
        # editing controls in their original grid.
        for column, button in enumerate(primary_buttons):
            grid.addWidget(button, 0, column)
        back = buttons[-2]
        column = len(primary_buttons)
        if compact:
            grid.addWidget(back, 1, 0)
            grid.setColumnStretch(1, 1)
        else:
            grid.setColumnStretch(column, 1)
            grid.addWidget(back, 0, column + 1)
        return
    for column, button in enumerate(primary_buttons):
        grid.addWidget(button, 0, column)
    if compact:
        grid.addWidget(buttons[-2], 1, 0)
        grid.addWidget(buttons[-1], 1, 1)
        grid.setColumnStretch(1, 1)
    else:
        spacer = len(buttons) - 2
        grid.setColumnStretch(spacer, 1)
        grid.addWidget(buttons[-2], 0, spacer + 1)
        grid.addWidget(buttons[-1], 0, spacer + 2)


def _edit_selected(window):
    if getattr(window, "_quote_scheme_read_only", False):
        return
    item = _selected_item(window)
    if item is None:
        return
    if is_standalone(item):
        AttachmentEditor(window, item).exec()
        return
    window._scheme2_edit_item = item
    # Every edit is a new quotation; the old row remains untouched until the
    # new database-backed calculation succeeds and replaces that exact row.
    window._scheme2_new_quote_required = True
    window._scheme2_active_settings = None
    from attachment_v2_client import new_quote_attachment_selection, copied_attachment_name_selection
    names_only = item.get('attachment_selection_mode') == 'manual_names'
    window._attachment_names_manual_only = names_only
    window._scheme2_attachments_manual = True
    if names_only:
        preserved_attachments, seen = [], set()
        for row in item.get('attachments', []):
            selected = copied_attachment_name_selection(row)
            key = (selected['item_name'],selected.get('category_level1'),bool(selected.get('custom')))
            if key not in seen:
                seen.add(key);preserved_attachments.append(selected)
    else:
        preserved_attachments = [new_quote_attachment_selection(row) for row in item.get("attachments", [])]
    window.load_draft_item(item)
    window._attachment_names_manual_only = names_only
    window.attachments = preserved_attachments
    if names_only:
        window.attachment_default_opt_outs = set()
        window.attachment_default_quantity_overrides = set()
        from layout_refresh import _sync_door_count_default_quantities
        _sync_door_count_default_quantities(window, previous_counts=())
    window._scheme2_new_quote_required = True
    window._scheme2_active_settings = None
    window.quote_date.setDate(QDate.currentDate())
    retire_quote_request(window)
    window.current_result = None
    window._formula_base_result = None
    window.pending_quote_signature = None
    window._attachment_v2_line_id = None
    window._v2_confirmation_inputs = []
    timer = getattr(window, '_v2_environment_timer', None)
    if timer is not None:
        timer.stop()
    window._v2_preview_generation = getattr(window, '_v2_preview_generation', 0) + 1
    window.weight_edit.clear()
    window.area_edit.clear()
    for labels in (window.formula_labels, window.quick_labels):
        for label in labels.values():
            label.setText("—")
    window.risk_label.setText("编辑订单将重新取价，完成后替换原订单；请修改配置后加入报价。")
    window._scheme2_attachments_manual = True
    refresh = getattr(window, "update_attachment_view", None)
    if callable(refresh):
        refresh()
    _refresh_scheme2_attachment_summary(window)
    window.scheme2_name_edit.setText(str(item.get("name") or item.get("model_code") or ""))
    window.show_section(OPTION_ROUTE)


def _cost_cell_changed(window, row, column):
    if _received_cost_view(window): return
    # Read-only protection may redraw, so first ignore our own table updates.
    if getattr(window, "_scheme2_refreshing", False) or column not in EDITABLE_COLUMNS:
        return
    if getattr(window, "_quote_scheme_read_only", False):
        window.refresh_summary()
        return
    items = getattr(window, "draft_items", [])
    if not 0 <= row < len(items):
        return
    cell = window.summary_table.item(row, column)
    if cell is None:
        return
    if column == 1:
        if not _update_quote_item_name(window, items[row], cell.text()):
            window.refresh_summary()
        return
    if column == QUICK_FREIGHT_COLUMN and not cell.text().strip():
        items[row].update(quick_freight_basis=QUICK_FREIGHT_BASIS, quick_freight_mode="FOLLOW_COST")
        items[row].pop("quick_freight_fee", None)
        items[row].pop("quote_display", None)
        window.refresh_summary()
        return
    value = _number(cell.text(), -1)
    if not math.isfinite(value) or value < 0:
        window.refresh_summary()
        return
    item = items[row]
    if column == QUICK_FREIGHT_COLUMN:
        item.update(quick_freight_fee=money(value), quick_freight_mode="MANUAL", quick_freight_basis=QUICK_FREIGHT_BASIS)
        item.pop("quote_display", None)
    elif column == 19:
        item["freight_fee"] = money(value)
        item.update(freight_mode='MANUAL', freight_basis=AUTO_FREIGHT_BASIS)
    elif column == 4:
        item["quantity"] = max(1, int(value))
        drawing_ref = getattr(window, "_draft_drawing_refs", {}).get(id(item))
        if drawing_ref and drawing_ref[0] is not None:
            drawing_ref[0]["quantity"] = item["quantity"]
    else:
        item["quick_discount"] = value
    item["pricing_basis"] = PRICING_BASIS
    window.refresh_summary()


def _cost_cell_clicked(window, row, column):
    if _received_cost_view(window):
        if column == 23: window.quote_management.delivery.show_cost_detail(row)
        elif column in (FIXED_QUOTE_COLUMN, DISCOUNTED_QUOTE_COLUMN):
            window.quote_management.delivery.show_price_breakdown(row, column)
        return
    if getattr(window, "_quote_scheme_read_only", False) and column in (2, 5):
        return
    items = getattr(window, "draft_items", [])
    if items and row == len(items) and column == 5:
        AttachmentSummaryDialog(window).exec()
        return
    if not 0 <= row < len(items):
        return
    item = items[row]
    if column == 2:
        product = _cost_product(item)
        targets = [candidate for candidate in items if _cost_product(candidate) == product
                   and (not is_standalone(item) or (candidate.get('attachments') or [{}])[0].get('item_name') == (item.get('attachments') or [{}])[0].get('item_name'))]
        FaceDiscountEditor(window, item, targets).exec()
    elif column == 5:
        AttachmentEditor(window, item).exec()
    elif column == 23:
        _show_detail(window, item)
    elif column in (FIXED_QUOTE_COLUMN, DISCOUNTED_QUOTE_COLUMN):
        _show_quick_price_breakdown(window, item, column)


def _sync_sidebar(window):
    if _received_cost_view(window): return
    if not hasattr(window, "scheme2_defaults") or not hasattr(window, "scheme2_cost_controls"):
        return
    item = _selected_item(window)
    if isinstance(item, dict):
        existing = dict(item.get("scheme2_cost_settings") or {})
        code = str(item.get("material_code") or "").strip().upper()
        if code in MATERIAL_PRICE_KEYS and MATERIAL_PRICE_KEYS[code] not in existing and "stainless_price" not in existing:
            existing[MATERIAL_PRICE_KEYS[code]] = _current_material_unit_price(item) or STAINLESS_DEFAULT_PRICES[code]
        state = migrate_material_prices(existing, code, window.scheme2_defaults)
        item["scheme2_cost_settings"] = state
    else:
        state = window.scheme2_defaults
    for key, control in window.scheme2_cost_controls.items():
        with QSignalBlocker(control):
            control.setValue(_number(state.get(key), window.scheme2_defaults[key]))
    for field in getattr(window, "scheme2_cost_fields", {}).values():
        field.show()
    surface_control = getattr(window, "scheme2_cost_controls", {}).get("surface_price")
    if isinstance(surface_control, QDoubleSpinBox):
        surface_control.setPrefix("")
    if hasattr(window, "scheme2_compact_key"):
        _sync_compact_control(window)
    edit_coefficients = getattr(window, "scheme2_cost_edit_coefficients", None)
    if edit_coefficients is not None:
        edit_coefficients.setEnabled(not getattr(window, "_quote_scheme_read_only", False))


def _sync_cost_selection_detail(window):
    if _received_cost_view(window):
        window.quote_management.delivery.sync_cost_selection(); return
    values = getattr(window, "scheme2_cost_selection_values", None)
    if not isinstance(values, dict):
        return
    table = window.summary_table
    row = _selected_row(window)
    has_item = 0 <= row < len(getattr(window, "draft_items", []))
    _fill_cost_selection_detail(window, row, has_item)
    from cost_recovery import sync_action
    sync_action(window)


def _fill_cost_selection_detail(window, row, has_item):
    """Mirror displayed cells, including frozen received versions, without repricing."""
    table = window.summary_table
    values = getattr(window, "scheme2_cost_selection_values", {})
    context = getattr(window, "scheme2_cost_selection_context", None)
    if context is not None:
        if has_item:
            name = table.item(row, 1)
            specification = table.item(row, 3)
            context.setText(f"{name.text() if name else '—'} · {specification.text() if specification else '—'}")
        else:
            context.clear()
        context.setVisible(has_item)
    issue = getattr(window, "scheme2_cost_selection_issue", None)
    if issue is not None:
        message = ""
        errors = []
        if has_item and not _received_cost_view(window):
            formula = _formula(window.draft_items[row])
            allocation = formula.get('cost_allocation') or {}
            errors = allocation.get('errors') or []
            message = errors[0] if errors else formula.get('tax_cost_error') or formula.get('tax_cost_notice') or ""
            if len(errors) > 1:
                message += f"（另有 {len(errors) - 1} 项，见成本单元格提示）"
        notice_only = has_item and not errors and not _formula(window.draft_items[row]).get('tax_cost_error')
        issue.setText(("成本提示：" if notice_only else "成本待处理：") + message if message else "")
        issue.setToolTip("；".join(errors) if errors else message)
        issue.setVisible(bool(message))
    for column, label in values.items():
        cell = table.item(row, column) if has_item else None
        text = cell.text().strip() if cell is not None else "—"
        missing = text in ('', '—', '未记录')
        tooltip = cell.toolTip() if cell is not None else ''
        if missing:
            text = "—"
            if has_item:
                tooltip = '该条目／版本未记录此项数据。' + ('\n' + tooltip if tooltip else '')
        elif column == 22:
            text += ' kg'
        elif column == 5:
            text = text.removesuffix(' ›')
        label.setText(text)
        label.setToolTip(tooltip or text)
        if isinstance(label, QPushButton):
            label.setEnabled(has_item and not missing and text != '待重算')
        if column == 16:
            label.setToolTip('仅计固定成本附件；公式成本附件已分别归入材料、喷涂、辅材和人工。' + ('\n' + tooltip if tooltip else ''))


def _layout_cost_selection_detail(window, available_width):
    groups = getattr(window, "scheme2_cost_selection_groups", None)
    grid = getattr(window, "scheme2_cost_selection_grid", None)
    if not groups or grid is None:
        return
    logical_width = available_width / max(.1, getattr(window, '_scheme2_scale', 1))
    stacked = logical_width < COST_SELECTION_METRICS['stack_width']
    columns = 2 if logical_width < COST_SELECTION_METRICS['compact_width'] else 4
    mode = (stacked, columns)
    if getattr(window, "_scheme2_cost_detail_columns", None) == mode:
        return
    window._scheme2_cost_detail_columns = mode
    divider = window.scheme2_cost_selection_divider
    for group, _metrics, _tiles in groups:
        grid.removeWidget(group)
    grid.removeWidget(divider)
    grid.setColumnStretch(2, 0 if stacked else 1)
    grid.addWidget(groups[0][0], 0, 0)
    grid.addWidget(divider, 1, 0) if stacked else grid.addWidget(divider, 0, 1)
    grid.addWidget(groups[1][0], 2, 0) if stacked else grid.addWidget(groups[1][0], 0, 2)
    divider.setFrameShape(QFrame.Shape.HLine if stacked else QFrame.Shape.VLine)
    divider.setMinimumSize(0, 0)
    divider.setMaximumSize(16777215, 16777215)
    divider.setFixedHeight(1) if stacked else divider.setFixedWidth(1)
    for _group, metrics, tiles in groups:
        for index, tile in enumerate(tiles):
            metrics.removeWidget(tile)
            span = 2 if _group is groups[0][0] and COST_SELECTION_QUICK_COLUMNS[index] == 11 else 1
            metrics.addWidget(tile, index // columns, index % columns, 1, span)
        for column in range(4):
            metrics.setColumnStretch(column, 1 if column < columns else 0)


def _select_cost_item_for_current_material(window):
    """Select the latest cost row matching the material left on the option page."""

    material_combo = getattr(window, "material_combo", None)
    if not isinstance(material_combo, QComboBox):
        return
    material_code = str(material_combo.currentData() or "").strip().upper()
    if not material_code:
        return
    items = getattr(window, "draft_items", [])
    matching_row = next((
        row for row in range(len(items) - 1, -1, -1)
        if str(items[row].get("material_code") or "").strip().upper() == material_code
    ), -1)
    if matching_row >= 0:
        window.summary_table.selectRow(matching_row)
        _sync_sidebar(window)


def _received_cost_view(window):
    return bool(getattr(getattr(getattr(window,'quote_management',None),'delivery',None),'cost_active',False))


def _refresh_item_cost(item, defaults, *, read_only):
    if not read_only:
        from cost_recovery import reconcile_ganged_rounding
        reconcile_ganged_rounding(item)
        _remove_zero_quantity_installation_boards(item)
        item['manufacturing_cost_basis'] = MANUFACTURING_BASIS
        item['tax_cost_basis'] = TAX_COST_BASIS
        item['gross_margin_basis'] = GROSS_MARGIN_BASIS
    _repair_missing_material_prices(item, defaults)
    if not read_only:
        sync_item_freight(item)
        _recalculate_item_management(item)


def _refresh_cost_table(window):
    add_independent = getattr(window, 'scheme2_cost_add_independent', None)
    if add_independent is not None:
        add_independent.setEnabled(not (_received_cost_view(window) or getattr(window, '_quote_scheme_read_only', False)
                                       or getattr(window, '_name_scope_foreign', False) or getattr(window, '_scheme2_document_busy', False)))
    if _received_cost_view(window):
        window.quote_management.delivery.render_cost(); return
    table = window.summary_table
    items = getattr(window, "draft_items", [])
    selected = _selected_row(window)
    window._scheme2_refreshing = True
    try:
        empty = getattr(window, "scheme2_cost_empty", None)
        generate = getattr(window, "scheme2_cost_generate", None)
        if empty is not None:
            empty.setGeometry(table.viewport().rect())
            empty.setVisible(not items)
            empty.raise_()
        if generate is not None:
            generate.setEnabled(bool(items) and all(not is_standalone(item) or standalone_ready(item) for item in items))
        if not items:
            table.setRowCount(0)
            table.setColumnHidden(MATERIAL_DIFFERENCE_COLUMN, True)
            window._scheme2_tax_error_signature = ()
            return
        table.setColumnHidden(
            MATERIAL_DIFFERENCE_COLUMN,
            not any(str(item.get("material_code") or "").strip().upper() == "SUS316" for item in items),
        )
        table.setRowCount(len(items) + 1)
        read_only = _quote_remark_readonly(window)
        defaults = getattr(window, "scheme2_defaults", None)
        for row, item in enumerate(items):
            _refresh_item_cost(item, defaults, read_only=read_only)
            canonical = list(_row_values(item))
            if is_standalone(item):
                canonical[12] = ((item.get('attachments') or [{}])[0].get('item_name') or '附件') + ' · 编辑'
            canonical[0] = row + 1
            values = [canonical[index] for index in COST_DISPLAY_ORDER]
            for column, value in enumerate(values):
                if column == MATERIAL_DIFFERENCE_COLUMN and str(item.get("material_code") or "").strip().upper() != "SUS316" and not _formula(item).get("thickness_comparison"):
                    text = "—"
                else:
                    text = _money(value) if column in MONEY_COLUMNS else str(value)
                cell = QTableWidgetItem(text)
                if column == MANUFACTURING_COLUMN and not has_manufacturing_cost(item):
                    cell.setText('未记录')
                elif column == MANUFACTURING_COLUMN and canonical[27] is None:
                    cell.setText('—')
                if column == TAX_COST_COLUMN:
                    cell.setText("未记录" if not has_tax_cost(item) else "待核对" if _formula(item).get("tax_cost_error") else _money(canonical[29]) if canonical[29] is not None else "—")
                    cell.setToolTip("税费＝（报价－材料成本－辅材成本－附件成本－成本运费－喷涂成本）×0.15；计入成本单价和净利率，毛利率不扣税费。")
                    if _formula(item).get('tax_cost_notice'):
                        cell.setToolTip(cell.toolTip() + '\n' + _formula(item)['tax_cost_notice'])
                if _formula(item).get("tax_cost_error") and column in (12, 20, NET_MARGIN_COLUMN):
                    cell.setText("待核对" if column != NET_MARGIN_COLUMN else "—")
                    cell.setToolTip(_formula(item)["tax_cost_error"])
                if is_standalone(item) and not standalone_ready(item):
                    if column in MONEY_COLUMNS or column in (21, 22, NET_MARGIN_COLUMN):
                        cell.setText('—')
                    if column == 3:
                        cell.setText('待完善')
                    if column == 5:
                        cell.setText('完善规格 / 参数')
                    cell.setToolTip(item.get('standalone_error') or '点击面价明细，完善该附件自身规格及成本参数')
                allocation=(_formula(item).get('cost_allocation') or {})
                if allocation and not allocation.get('complete') and column in (13,14,15,17):
                    cell.setText('待重算');cell.setToolTip('；'.join(allocation.get('errors') or []))
                if column not in EDITABLE_COLUMNS:
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column == 1:
                    cell.setToolTip("双击修改名称，点击其他单元格确认；名称不能为空")
                if column in (2, 5, 23, FIXED_QUOTE_COLUMN, DISCOUNTED_QUOTE_COLUMN):
                    cell.setForeground(QColor("#185FA5"))
                    font = cell.font()
                    font.setUnderline(True)
                    cell.setFont(font)
                if column in (FIXED_QUOTE_COLUMN, DISCOUNTED_QUOTE_COLUMN):
                    cell.setToolTip('单台／单套金额；点击查看类目明细。固定报价＋折扣面价＝报价。折扣面价已应用当前折扣系数。')
                if column in MONEY_COLUMNS:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                cell.setBackground(QColor(COST_COLUMN_BACKGROUNDS[column]))
                if column in (21, NET_MARGIN_COLUMN):
                    cell.setForeground(QColor("#D97706"))
                    cell.setToolTip((GROSS_TOOLTIP if item.get('gross_margin_basis') == GROSS_MARGIN_BASIS else '历史记录沿用原毛利率口径，未按当前成本运费规则重算。') if column == 21 else NET_TOOLTIP)
                if column == 19:
                    mode = '自动' if item.get('freight_mode') == 'AUTO' and item.get('freight_basis') == AUTO_FREIGHT_BASIS else '人工/已保存'
                    cell.setToolTip(f"当前运费：{mode}。默认每套自制件重量×1元/kg；双击可改人工金额，不参与折扣，总运费再乘订单数量。")
                if column == QUICK_FREIGHT_COLUMN:
                    mode = '人工' if item.get('quick_freight_mode') == 'MANUAL' else '跟随成本运费'
                    cell.setToolTip(f'快速报价单台运费：{mode}。已包含在报价中，报价总价＝报价×数量；修改不回写成本运费。清空可恢复跟随成本运费。')
                if column == MATERIAL_DIFFERENCE_COLUMN and _formula(item).get('thickness_comparison'):
                    cell.setToolTip(thickness_surcharge_explanation(item) + '\n此栏同时包含既有材质差价，料厚补价不重复计入柜体面价。')
                if column == MANUFACTURING_COLUMN:
                    cell.setToolTip('单台／单套制造成本＝本行报价×4%；订购数量在制造成本总额中只乘一次。')
                if column == 22:
                    cell.setToolTip("单台／单套重量（kg）=柜体含损耗计价重量＋JP横梁/纵梁/左右立柱辅材重量＋当前附件单件重量×附件自身数量；扣减安装板按减项统计。\nJP辅材按已确认公式含1.2系数，不重复乘损耗或台数；底部汇总再乘订单数量。无有效重量数据的附件不计入。")
                table.setItem(row, column, cell)
        total_row = len(items)
        quantity_total = sum(max(1, int(_number(item.get("quantity", 1), 1))) for item in items)
        complete = all(not is_standalone(item) or standalone_ready(item) for item in items)
        quote_total = money_sum(_row_values(item)[16] for item in items)
        tax_errors = [(row + 1, item) for row, item in enumerate(items) if _formula(item).get("tax_cost_error")]
        if generate is not None and tax_errors:
            generate.setEnabled(False)
        cost_total = money_sum(_row_values(item)[18] for item in items)
        weight_total = sum(
            _self_made_weight(item) * max(1, int(_number(item.get("quantity", 1), 1)))
            for item in items
        )
        production_costs = [_item_gross_cost_total(item) for item in items]
        gross_margin = profit_rate(quote_total, money_sum(production_costs)) if complete and all(value is not None for value in production_costs) else None
        net_margin = profit_rate(quote_total, cost_total) if complete and all(_formula(item).get('total_cost') is not None for item in items) else None
        for column in range(len(HEADERS)):
            if column == 0:
                text = "汇总"
            elif column == 4:
                text = str(quantity_total)
            elif column == 5:
                attachment_count = sum(sum(isinstance(source, dict) for source in item.get("attachments", []))
                                       for item in items)
                text = f"{attachment_count} 项 ›"
            elif column == 11:
                text = _money(quote_total) if complete else '待完善'
            elif column == 20:
                text = '待核对' if tax_errors else _money(cost_total) if complete else '待完善'
            elif column == 21:
                text = profit_percentage(gross_margin)
            elif column == NET_MARGIN_COLUMN:
                text = profit_percentage(net_margin)
            elif column == TAX_COST_COLUMN:
                known = complete and all(_row_values(item)[29] is not None for item in items)
                text = "待核对" if tax_errors else _money(money_sum(money_product(_row_values(item)[29], max(1, int(_number(item.get("quantity", 1), 1)))) for item in items)) if known else "未记录" if complete else "待完善"
            elif column == QUICK_FREIGHT_COLUMN:
                text = _money(money_sum(money_product(quick_freight_fee(item), max(1, int(_number(item.get("quantity", 1), 1)))) for item in items)) if complete else "待完善"
            elif column == MANUFACTURING_COLUMN:
                known_manufacturing=complete and all(_row_values(item)[27] is not None for item in items)
                text = _money(money_sum(money_product(_row_values(item)[27], max(1, int(_number(item.get('quantity', 1), 1)))) for item in items)) if known_manufacturing else '待完善' if not complete else '未记录'
            elif column == 22:
                text = _money(weight_total)
            else:
                text = "—"
            cell = QTableWidgetItem(text)
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsSelectable)
            font = cell.font()
            font.setBold(True)
            if column == 5:
                font.setUnderline(True)
                cell.setForeground(QColor("#185FA5"))
                cell.setToolTip("累计所有产品行（含复制行）的附件项数；点击查看汇总，同名同规格合并并累计数量、成本和金额")
            cell.setFont(font)
            cell.setBackground(QColor(COST_COLUMN_BACKGROUNDS[column]))
            if column in (21, NET_MARGIN_COLUMN):
                cell.setForeground(QColor("#D97706"))
                gross_tip = GROSS_TOOLTIP if all(item.get('gross_margin_basis') == GROSS_MARGIN_BASIS for item in items) else '汇总沿用各行历史毛利率口径，不按当前规则重算旧版本。'
                cell.setToolTip((gross_tip if column == 21 else NET_TOOLTIP) + ' 汇总按全表金额计算，不取各行百分比平均值。')
            table.setItem(total_row, column, cell)
        if 0 <= selected < len(items):
            table.selectRow(selected)
    finally:
        window._scheme2_refreshing = False
        _sync_sidebar(window)
        _sync_cost_selection_detail(window)
    problems = [(i + 1, item.get("name") or item.get("product_code") or "未命名", _formula(item).get("tax_cost_error")) for i, item in enumerate(items) if _formula(item).get("tax_cost_error_code") == "NEGATIVE_BASE"]
    signature = tuple(problems)
    if signature != getattr(window, "_scheme2_tax_error_signature", ()):
        window._scheme2_tax_error_signature = signature
        if problems and not _quote_remark_readonly(window) and callable(getattr(window, "show_error", None)):
            window.show_error("\n".join(f"第{row}行（{name}）：{error}" for row, name, error in problems))


def _find_nav(window):
    buttons = [button for button in getattr(window, "nav_buttons", []) if isinstance(button, QPushButton)]
    return buttons[0].parentWidget() if buttons else None


def _configure_navigation(window):
    nav = _find_nav(window)
    window.scheme2_nav = nav
    wanted = {}
    spare = []
    for button in list(getattr(window, "nav_buttons", [])):
        text = button.text().replace("&", "").strip()
        if text == "报价计算":
            wanted[OPTION_ROUTE] = button
        elif text == "报价清单":
            wanted[COST_ROUTE] = button
        else:
            button.hide()
            spare.append(button)
    if OPTION_ROUTE not in wanted or COST_ROUTE not in wanted:
        visible = [button for button in getattr(window, "nav_buttons", []) if isinstance(button, QPushButton)]
        wanted.setdefault(OPTION_ROUTE, visible[0])
        wanted.setdefault(COST_ROUTE, visible[-1])
    wanted[QUOTE_ROUTE] = spare.pop(0) if spare else QPushButton(nav)
    # Do not leave the retired recognition/cabinet-summary navigation controls
    # hidden in the live sidebar.  Keeping those buttons around made it easy
    # for a later compatibility pass to reveal the removed workbench again.
    for retired_button in spare:
        if nav is not None and nav.layout() is not None:
            nav.layout().removeWidget(retired_button)
        retired_button.setParent(None)
        retired_button.deleteLater()
    labels = {OPTION_ROUTE: "选型配置", COST_ROUTE: "成本计算", QUOTE_ROUTE: "报价单"}
    for route, button in wanted.items():
        button.show()
        button.setText(labels[route])
        button.setIcon(button.icon().__class__())
        button.setFixedHeight(NAV_BUTTON_HEIGHT)
        try:
            button.clicked.disconnect()
        except RuntimeError:
            pass
        button.clicked.connect(lambda _checked=False, value=route: window.show_section(value))
    window.nav_buttons = [wanted[OPTION_ROUTE], wanted[COST_ROUTE], wanted[QUOTE_ROUTE]]
    window.nav_routes = (
        (OPTION_ROUTE, "选型配置", "", None),
        (COST_ROUTE, "成本计算", "", None),
        (QUOTE_ROUTE, "报价单", "", None),
    )
    if nav is not None:
        nav.setFixedWidth(NAV_EXPANDED_WIDTH)
        nav.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if nav.layout() is not None:
            nav.layout().setContentsMargins(12, 14, 12, 12)
            nav.layout().setSpacing(9)
        for name in ("brandBlock", "navSectionLabel", "navFooter"):
            child = nav.findChild(QWidget, name)
            if child is not None:
                child.hide()
        nav_brand = QFrame()
        nav_brand.setObjectName("scheme2NavBrand")
        nav_brand_layout = QHBoxLayout(nav_brand)
        nav_brand_layout.setContentsMargins(0, 0, 0, 6)
        nav_brand_layout.setSpacing(7)
        save_button = QToolButton()
        save_button.setObjectName("scheme2SaveButton")
        save_button.setIcon(window.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton))
        save_button.setAccessibleName("保存当前订单进度")
        save_button.setToolTip("保存当前页面、图纸、报价、成本明细及报价单")
        save_button.setFixedSize(30, 30)
        save_button.clicked.connect(lambda: _manual_save_order_workspace(window))
        nav_brand_layout.addWidget(save_button)
        nav_brand_layout.addStretch(1)
        window.scheme2_save_button = save_button
        nav.layout().insertWidget(0, nav_brand)
        collapse = QPushButton("«")
        collapse.setObjectName("scheme2CollapseButton")
        collapse.setFixedSize(28, 28)
        collapse.clicked.connect(lambda: _set_nav_collapsed(window, True, manual=True))
        nav_layout = nav.layout()
        while nav_layout.count():
            nav_layout.takeAt(0)
        nav_layout.addWidget(nav_brand)
        nav_layout.addWidget(wanted[OPTION_ROUTE])
        nav_layout.addWidget(wanted[COST_ROUTE])
        nav_layout.addWidget(wanted[QUOTE_ROUTE])
        nav_layout.addStretch(1)
        nav_layout.addWidget(collapse, 0, Qt.AlignmentFlag.AlignLeft)
    expand = QPushButton("»", window)
    expand.setObjectName("scheme2ExpandButton")
    expand.setFixedSize(22, 74)
    expand.clicked.connect(lambda: _set_nav_collapsed(window, False, manual=True))
    expand.hide()
    expand.raise_()
    window.scheme2_expand_button = expand
    window._scheme2_nav_manual = None


def _set_nav_collapsed(window, collapsed, manual=False):
    if manual:
        window._scheme2_nav_manual = collapsed
    nav = getattr(window, "scheme2_nav", None)
    if nav is not None:
        nav.setVisible(not collapsed)
    expand = getattr(window, "scheme2_expand_button", None)
    if expand is not None:
        expand.setVisible(collapsed and window.stack.currentIndex() != DETAIL_ROUTE)
        expand.raise_()


def _apply_navigation_state(window):
    route = window.stack.currentIndex()
    forced = route == DETAIL_ROUTE
    responsive = window.width() < 1100
    manual = getattr(window, "_scheme2_nav_manual", None)
    collapsed = forced or (manual if manual is not None else responsive)
    _set_nav_collapsed(window, bool(collapsed))
    if route == DETAIL_ROUTE:
        window.scheme2_expand_button.hide()


def _detach(widget):
    if widget is None:
        return None
    parent = widget.parentWidget()
    layout = parent.layout() if parent is not None else None
    if layout is not None:
        layout.removeWidget(widget)
    return widget


def _option_field(window, title, control, provenance=None):
    block = QFrame()
    block.setObjectName("scheme2OptionField")
    layout = QVBoxLayout(block)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = None
    if title:
        label = QLabel(title)
        label.setObjectName("scheme2OptionLabel")
        layout.addWidget(label)
    shell = QFrame()
    shell.setObjectName("scheme2OptionControlShell")
    shell.setProperty("provenanceState", "pending" if provenance else "plain")
    shell_layout = QHBoxLayout(shell)
    shell_layout.setContentsMargins(0, 0, 7 if isinstance(control, QComboBox) else (8 if provenance else 0), 0)
    shell_layout.setSpacing(6)
    control.setMinimumWidth(0)
    control.setMaximumWidth(16777215)
    control.setMinimumHeight(50)
    control.setVisible(True)
    shell_layout.addWidget(control, 1)
    if provenance:
        badge = QLabel("待识别")
        badge.setObjectName("scheme2ProvenancePending")
        shell_layout.addWidget(badge)
        window.scheme2_provenance_labels[provenance] = badge
    if isinstance(control, QComboBox):
        control.view().setObjectName("scheme2OptionDropdown")
    layout.addWidget(shell)
    block._scheme2_label = label
    block._scheme2_shell = shell
    return block


def _promote_option_label(field):
    """Use the same typography as the 门型 section heading."""

    label = getattr(field, "_scheme2_label", None)
    if isinstance(label, QLabel):
        label.setObjectName("scheme2OptionGroupTitle")


def _json_order_value(value):
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, dict):
        return {str(key): _json_order_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_order_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _order_workspace_payload(window):
    from quote_order_nature import current as current_order_nature
    _save_current_scheme2_page(window)
    detail_item = getattr(window, "_scheme2_detail_item", None)
    detail_index = next((
        index for index, item in enumerate(getattr(window, "draft_items", []))
        if item is detail_item
    ), -1)
    pages = []
    for page in getattr(window, "_scheme2_drawing_pages", []):
        if isinstance(page, dict):
            pages.append({key: deepcopy(value) for key, value in page.items()
                          if key not in {"item", "pixmap", "_page_scan"}})
    return _json_order_value({
        "pricing_basis": PRICING_BASIS,
        "option_state": _capture_scheme2_page_state(window),
        "drawing_pages": pages,
        "drawing_page_index": int(getattr(window, "_scheme2_drawing_page_index", -1)),
        "draft_items": deepcopy((getattr(getattr(window, 'quote_management', None), 'latest_workspace', None) or {}).get('items', getattr(window, "draft_items", []))),
        "company": (getattr(getattr(window, 'quote_management', None), 'latest_workspace', None) or {}).get('company', window.scheme2_company.currentText() if hasattr(window, "scheme2_company") else ""),
        "quote_management": deepcopy(getattr(window, '_qm_state', {})),
        "order_nature": (getattr(getattr(window, 'quote_management', None), 'latest_workspace', None) or {}).get('order_nature', current_order_nature(window)),
        "active_route": int(window.stack.currentIndex()),
        "detail_item_index": detail_index,
    })


def _order_workspace_cache_dir(order_number):
    root = os.environ.get("AI_QUOTE_ORDER_CACHE_ROOT") or ORDER_WORKSPACE_ROOT
    key = hashlib.sha256(order_number.encode("utf-8")).hexdigest()
    return Path(root) / "order-workspaces" / key


def _resolve_workspace_drawing_source(order_number, source_path):
    source = Path(str(source_path or ""))
    if source.is_file():
        return source
    migrated = _order_workspace_cache_dir(order_number) / "drawings" / source.name
    return migrated if source.name and migrated.is_file() else source


def _save_local_order_workspace(order_number, payload):
    folder = _order_workspace_cache_dir(order_number)
    drawings = folder / "drawings"
    drawings.mkdir(parents=True, exist_ok=True)
    local_payload = deepcopy(payload)
    copied = {}
    for page in local_payload.get("drawing_pages") or []:
        source = _resolve_workspace_drawing_source(order_number, page.get("source_path"))
        if not source.is_file():
            continue
        source_key = str(source.resolve()).casefold()
        stored = copied.get(source_key)
        if stored is None:
            if source.resolve().parent == drawings.resolve():
                stored = source.resolve()
            else:
                stored = drawings / f"{hashlib.sha256(source_key.encode('utf-8')).hexdigest()[:16]}{source.suffix.lower()}"
                if not stored.is_file() or stored.stat().st_size != source.stat().st_size:
                    shutil.copy2(source, stored)
            copied[source_key] = stored
        page["source_path"] = str(stored)
        page["key"] = f"{str(stored).casefold()}#page={int(page.get('page_index', 0)) + 1}"
    temporary = folder / "workspace.json.tmp"
    target = folder / "workspace.json"
    temporary.write_text(json.dumps(local_payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)
    return local_payload


def _load_local_order_workspace(order_number):
    path = _order_workspace_cache_dir(order_number) / "workspace.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    for page in payload.get("drawing_pages") or []:
        source = _resolve_workspace_drawing_source(order_number, page.get("source_path"))
        if source.is_file():
            page["source_path"] = str(source)
            page["key"] = f"{str(source).casefold()}#page={int(page.get('page_index', 0)) + 1}"
    return payload


def _write_order_workspace_file(order_number, payload, destination):
    """Write a portable order workspace, including imported drawings."""
    destination = Path(destination)
    if destination.suffix.lower() != ORDER_WORKSPACE_SUFFIX:
        destination = destination.with_suffix(ORDER_WORKSPACE_SUFFIX)
    portable = deepcopy(payload)
    drawing_sources = {}
    for page in portable.get("drawing_pages") or []:
        source = _resolve_workspace_drawing_source(order_number, page.get("source_path"))
        if not source.is_file():
            continue
        source_key = str(source.resolve()).casefold()
        stored = drawing_sources.get(source_key)
        if stored is None:
            archive_name = f"drawings/{hashlib.sha256(str(source.resolve()).casefold().encode('utf-8')).hexdigest()[:16]}{source.suffix.lower()}"
            drawing_sources[source_key] = (source, archive_name)
        else:
            archive_name = stored[1]
        page["source_path"] = archive_name
        page["key"] = f"{archive_name.casefold()}#page={int(page.get('page_index', 0)) + 1}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("workspace.json", json.dumps(portable, ensure_ascii=False))
        archive.writestr("order-number.txt", order_number)
        for source, archive_name in drawing_sources.values():
            archive.write(source, archive_name)
    temporary.replace(destination)
    return destination


def _read_order_workspace_file(path):
    """Read a portable workspace and restore its drawings to the local cache."""
    path = Path(path)
    with zipfile.ZipFile(path, "r") as archive:
        payload = json.loads(archive.read("workspace.json").decode("utf-8"))
        order_number = archive.read("order-number.txt").decode("utf-8").strip()
        if not isinstance(payload, dict) or not order_number:
            raise ValueError("无效的订单进度文件")
        drawing_dir = _order_workspace_cache_dir(order_number) / "drawings"
        drawing_dir.mkdir(parents=True, exist_ok=True)
        for page in payload.get("drawing_pages") or []:
            member = str(page.get("source_path") or "").replace("\\", "/")
            if not member.startswith("drawings/") or ".." in Path(member).parts:
                continue
            target = drawing_dir / Path(member).name
            target.write_bytes(archive.read(member))
            page["source_path"] = str(target)
            page["key"] = f"{str(target).casefold()}#page={int(page.get('page_index', 0)) + 1}"
    return order_number, payload


def _open_order_workspace_file(window, path):
    try:
        order_number, payload = _read_order_workspace_file(path)
        _save_local_order_workspace(order_number, payload)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        QMessageBox.warning(window, "打开失败", "订单进度文件无法读取或已经损坏。")
        return False
    window.scheme2_order_number.setText(order_number)
    _apply_order_workspace_payload(window, payload, f"已打开：{Path(path).name}")
    return True


def _register_order_workspace_file_type():
    """Associate portable order files with the currently running V0 client."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        import winreg
        executable = str(Path(sys.executable).resolve())
        file_type = "AIQuoteDualSystem.OrderWorkspace"
        entries = {
            rf"Software\Classes\{ORDER_WORKSPACE_SUFFIX}": file_type,
            rf"Software\Classes\{file_type}": "AI 双报价订单进度",
            rf"Software\Classes\{file_type}\DefaultIcon": f'"{executable}",0',
            rf"Software\Classes\{file_type}\shell\open\command": f'"{executable}" "%1"',
        }
        for key_path, value in entries.items():
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)
    except OSError:
        pass


def _apply_order_workspace_payload(window, payload, status):
    window._scheme2_loading_order = True
    try:
        window.draft_items = deepcopy(payload.get("draft_items") or [])
        pages = deepcopy(payload.get("drawing_pages") or [])
        window._scheme2_drawing_pages = pages
        window._scheme2_drawing_page_index = int(payload.get("drawing_page_index", -1))
        _restore_scheme2_page_state(window, payload.get("option_state") or {})
        company = str(payload.get("company") or "").strip()
        if company:
            window.scheme2_company.setCurrentText(company)
        manager = getattr(window, 'quote_management', None)
        if manager is not None:
            manager.load_state(payload)
        from name_login import user_id
        cached_scope=payload.get('_name_workspace_scope') or {}
        if not isinstance(cached_scope,dict):cached_scope={}
        if user_id() and (cached_scope.get('read_only') or (cached_scope.get('owner_user_id') and cached_scope['owner_user_id']!=user_id())):
            window._name_scope_foreign=True
            from quote_scheme_center import _apply_read_only
            _apply_read_only(window,True)
        window.refresh_summary()
        _refresh_quote_page(window)
        route = int(payload.get("active_route", OPTION_ROUTE))
        detail_index = int(payload.get("detail_item_index", -1))
        if route == DETAIL_ROUTE and 0 <= detail_index < len(window.draft_items):
            _show_detail(window, window.draft_items[detail_index])
        else:
            window.show_section(route if route in (OPTION_ROUTE, COST_ROUTE, QUOTE_ROUTE) else OPTION_ROUTE)
        _set_dirty(window, False)
        window.scheme2_order_number.setToolTip(status)
    finally:
        window._scheme2_loading_order = False


def _save_order_workspace(window, finished=None):
    order_number = window.scheme2_order_number.text().strip()
    if not order_number or getattr(window, "_scheme2_loading_order", False):
        if callable(finished):
            finished(False)
        return
    payload = _order_workspace_payload(window)
    try:
        _save_local_order_workspace(order_number, payload)
        local_saved = True
    except OSError:
        local_saved = False
    worker_class = getattr(window, "_scheme2_api_worker_class", None)
    if worker_class is None:
        if callable(finished):
            finished(local_saved)
        return
    worker = worker_class(window.base_url() + "/api/orders/workspace/save", {
        "order_number": order_number, "payload": payload,
    }, window)
    window._scheme2_order_save_worker = worker
    def completed(_value, success):
        window._scheme2_order_save_worker = None
        if callable(finished):
            finished(success or local_saved)

    worker.succeeded.connect(lambda value: completed(value, True))
    worker.failed.connect(lambda value: completed(value, False))
    worker.start()


def _manual_save_order_workspace(window):
    order_number = f"本机报价-{time.strftime('%Y%m%d-%H%M%S')}"
    button = getattr(window, "scheme2_save_button", None)
    default_path = str(Path.home() / f"{order_number}{ORDER_WORKSPACE_SUFFIX}")
    destination, _selected_filter = QFileDialog.getSaveFileName(
        window,
        "保存订单进度",
        default_path,
        f"AI 双报价订单 (*{ORDER_WORKSPACE_SUFFIX})",
    )
    if not destination:
        return
    try:
        saved_path = _write_order_workspace_file(order_number, _order_workspace_payload(window), destination)
        if button is not None:
            button.setToolTip(f"报价进度已保存：{saved_path}")
        _set_dirty(window, False)
    except OSError:
        if button is not None:
            button.setToolTip("指定文件保存失败")


def _schedule_order_workspace_save(window):
    if _received_cost_view(window): return
    return


def _load_order_workspace(window):
    order_number = window.scheme2_order_number.text().strip()
    if not order_number:
        return
    local_payload = _load_local_order_workspace(order_number)
    if local_payload is not None:
        _apply_order_workspace_payload(window, local_payload, "已从本机恢复订单进度及图纸")
    worker_class = getattr(window, "_scheme2_api_worker_class", None)
    if worker_class is None:
        return
    worker = worker_class(window.base_url() + "/api/orders/workspace/load", {"order_number": order_number}, window)
    window._scheme2_order_load_worker = worker
    window.scheme2_order_number.setToolTip("正在查询订单进度…")

    def loaded(result):
        window._scheme2_order_load_worker = None
        if window.scheme2_order_number.text().strip() != order_number:
            return
        payload = result.get("payload") if isinstance(result, dict) else None
        if not isinstance(payload, dict):
            if local_payload is None:
                window.scheme2_order_number.setToolTip("未找到该订单号的已保存进度")
            return
        from name_login import user_id
        if user_id() is not None:
            payload=deepcopy(payload)
            payload['_name_workspace_scope']=dict(owner_user_id=result.get('owner_user_id'),read_only=bool(result.get('legacy_read_only')))
        try:
            _save_local_order_workspace(order_number, payload)
        except OSError:
            pass
        _apply_order_workspace_payload(window, payload, "订单进度已恢复并同步到本机")
        from name_login import user_id
        if user_id() is not None:
            window._name_scope_foreign=bool(result.get('legacy_read_only') or (result.get('owner_user_id') and result['owner_user_id']!=user_id()))
            from quote_scheme_center import _apply_read_only
            _apply_read_only(window,window._name_scope_foreign or window._quote_scheme_status in ('QUOTED','CONTRACT','ARCHIVED','VOID'))

    worker.succeeded.connect(loaded)
    def failed(_message):
        window._scheme2_order_load_worker = None
        if window.scheme2_order_number.text().strip() == order_number:
            window.scheme2_order_number.setToolTip(
                "已从本机恢复；线上同步失败" if local_payload is not None
                else "订单进度读取失败，请检查网络后重试"
            )

    worker.failed.connect(failed)
    worker.start()


def _scheme2_combo_state(combo):
    return {
        "index": combo.currentIndex(),
        "data": combo.currentData(),
        "text": combo.currentText(),
    }


def _restore_scheme2_combo(combo, state):
    if not isinstance(state, dict):
        return
    with QSignalBlocker(combo):
        data = state.get("data")
        index = combo.findData(data) if data is not None else -1
        if index < 0:
            index = combo.findText(str(state.get("text") or ""), Qt.MatchFlag.MatchExactly)
        if index >= 0:
            combo.setCurrentIndex(index)
        elif combo.isEditable():
            combo.setEditText(str(state.get("text") or ""))


def _capture_scheme2_page_state(window):
    combos = {}
    for name in (
        "product_combo", "material_combo", "coating_combo", "scheme2_color_combo",
        "single_door_combo", "double_door_combo",
    ):
        combo = getattr(window, name, None)
        if isinstance(combo, QComboBox):
            combos[name] = _scheme2_combo_state(combo)
    spins = {}
    for name in ("quantity_spin", "cabinet_body_thickness_spin", "thickness_surcharge_coefficient_spin"):
        spin = getattr(window, name, None)
        if isinstance(spin, (QAbstractSpinBox, QComboBox)) and hasattr(spin, "value"):
            spins[name] = spin.value()
    return {
        "name": window.scheme2_name_edit.text() if hasattr(window, "scheme2_name_edit") else "",
        "specification": window.quote_spec_edit.text() if hasattr(window, "quote_spec_edit") else "",
        "combos": combos,
        "spins": spins,
        "attachments": deepcopy(getattr(window, "attachments", [])),
        "attachments_manual": bool(getattr(window, "_scheme2_attachments_manual", False)),
        "attachment_names_manual_only": bool(getattr(window, '_attachment_names_manual_only', False)),
        "manual_fields": set(getattr(window, "scheme2_manual_fields", set())),
        "dirty": bool(getattr(window, "_scheme2_dirty", False)),
        "door_position": deepcopy(getattr(window, '_door_position', None)),
        "ganged_cabinets": deepcopy(getattr(window, 'ganged_cabinets', [])),
    }


def _restore_scheme2_page_state(window, state):
    if not isinstance(state, dict):
        return
    window._attachment_names_manual_only = bool(state.get('attachment_names_manual_only', False))
    with QSignalBlocker(window.scheme2_name_edit):
        window.scheme2_name_edit.setText(str(state.get("name") or ""))
    with QSignalBlocker(window.quote_spec_edit):
        window.quote_spec_edit.setText(str(state.get("specification") or ""))
    for name, value in (state.get("combos") or {}).items():
        combo = getattr(window, name, None)
        if isinstance(combo, QComboBox):
            _restore_scheme2_combo(combo, value)
    for name, value in (state.get("spins") or {}).items():
        spin = getattr(window, name, None)
        if isinstance(spin, (QAbstractSpinBox, QComboBox)) and hasattr(spin, "setValue"):
            with QSignalBlocker(spin):
                spin.setValue(value)
    window._door_position = deepcopy(state.get('door_position'))
    _sync_door_position_controls(window)
    if isinstance(state.get('ganged_cabinets'), list):
        from layout_refresh import _render_ganged_cabinet_table, _set_ganged_controls_enabled
        window.ganged_cabinets = deepcopy(state['ganged_cabinets'])
        window.ganged_cabinet_count = len(window.ganged_cabinets) if len(window.ganged_cabinets) > 1 else 1
        window.ganged_cabinet_specification = state.get('specification', '') if len(window.ganged_cabinets) > 1 else ''
        _render_ganged_cabinet_table(window)
        _set_ganged_controls_enabled(window, len(window.ganged_cabinets) > 1)
        _refresh_scheme2_ganged_ui(window)
    window.attachments = deepcopy(state.get("attachments") or [])
    window._scheme2_attachments_manual = bool(state.get("attachments_manual", False))
    window.scheme2_manual_fields = set(state.get("manual_fields") or set())
    for key in ("dimensions", "material", "coating", "color"):
        if key in window.scheme2_manual_fields:
            _mark_manual(window, key)
        else:
            _mark_ai(window, key)
    refresh = getattr(window, "update_attachment_view", None)
    if callable(refresh):
        refresh()
    _refresh_scheme2_attachment_summary(window)
    _set_dirty(window, bool(state.get("dirty")))
    sync_thickness = getattr(window, '_sync_thickness_coefficient_state', None)
    if callable(sync_thickness): sync_thickness()


def _scheme2_page_entry(window, key):
    return next((entry for entry in getattr(window, "_scheme2_drawing_pages", []) if entry["key"] == key), None)


def _save_current_scheme2_page(window):
    pages = getattr(window, "_scheme2_drawing_pages", [])
    index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    if (
        0 <= index < len(pages)
        and pages[index].get("visited")
        and (pages[index].get("item") is not None or getattr(window, "_scheme2_dirty", False))
    ):
        pages[index]["state"] = _capture_scheme2_page_state(window)


def _sync_scheme2_add_action(window, quoted):
    add_button = getattr(window, "scheme2_add_button", None)
    if isinstance(add_button, QPushButton):
        add_button.setText("已加入" if quoted else "加入报价清单")
        add_button.setEnabled(True)


def _sync_scheme2_quoted_badge(window):
    badge = getattr(window, "scheme2_quoted_badge", None)
    if not isinstance(badge, QLabel):
        return
    pages = getattr(window, "_scheme2_drawing_pages", [])
    index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    quoted = 0 <= index < len(pages) and bool(pages[index].get("quoted"))
    badge.setVisible(quoted)
    _sync_scheme2_add_action(window, quoted)


def _sync_scheme2_page_navigation(window):
    pages = getattr(window, "_scheme2_drawing_pages", [])
    index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    preview = getattr(window, "quote_drawing_preview", None)
    if preview is not None:
        preview.previous.setEnabled(index > 0)
        preview.next.setEnabled(0 <= index < len(pages) - 1)
        preview.counter.setText(f"{index + 1} / {len(pages)}" if 0 <= index < len(pages) else "0 / 0")
    selector = getattr(window, "scheme2_page_selector", None)
    if isinstance(selector, QSpinBox):
        with QSignalBlocker(selector):
            selector.setRange(1 if pages else 0, len(pages))
            selector.setValue(index + 1 if 0 <= index < len(pages) else 0)
        selector.setEnabled(bool(pages))
    button = getattr(window, "_scheme2_import_button", None)
    if isinstance(button, QPushButton):
        button.setEnabled(True)
    completion = getattr(window, "scheme2_completion", None)
    if isinstance(completion, QLabel) and pages:
        recognized = sum(1 for entry in pages if entry.get("item") is not None)
        completion.setText(f"已识别 {recognized} / {len(pages)}")
    status = getattr(window, "scheme2_recognition_status", None)
    if isinstance(status, QLabel) and pages:
        recognized = sum(1 for entry in pages if entry.get("item") is not None)
        failed = sum(1 for entry in pages if entry.get("error"))
        active_key = getattr(window, "_scheme2_recognition_key", None)
        active_index = next((i for i, entry in enumerate(pages) if entry["key"] == active_key), -1)
        started = getattr(window, "_scheme2_recognition_started_at", None)
        elapsed = max(0.0, time.monotonic() - started) if started is not None else 0.0
        elapsed_text = f" · {elapsed:.1f}秒"
        if active_index >= 0:
            status.setText(f"图片识别进度：{recognized} / {len(pages)}，后台正在识别第 {active_index + 1} 页{elapsed_text}")
        elif recognized + failed >= len(pages):
            status.setText(f"图片识别完成：{recognized} / {len(pages)}{elapsed_text}")
            timer = getattr(window, "_scheme2_recognition_elapsed_timer", None)
            if isinstance(timer, QTimer):
                timer.stop()
        else:
            status.setText(f"图片识别进度：{recognized} / {len(pages)}{elapsed_text}")
        current_item = pages[index].get("item") if 0 <= index < len(pages) else None
        if isinstance(current_item, dict) and current_item.get("dimension_review_required"):
            status.setText(status.text() + " · 尺寸待核对")
            status.setToolTip(dimension_review_hint(current_item))
        else:
            status.setToolTip("")
    _sync_scheme2_quoted_badge(window)


def _show_scheme2_source_page(window, entry):
    preview = getattr(window, "quote_drawing_preview", None)
    if preview is None:
        return
    source = str(entry["source_path"])
    scan = entry.get("_page_scan")
    if scan is None:
        angle = (entry.get("document") or {}).get("page_auto_rotation")
        if angle in (0, 90, 180, 270):
            scan = entry["_page_scan"] = PageScan()
            scan.publish(angle)
    preview.set_document(entry["key"], source, source, page_index=int(entry["page_index"]),
                         page_scan=scan)
    _sync_scheme2_page_navigation(window)


def _restore_scheme2_drawing_on_option_page(window):
    pages = getattr(window, "_scheme2_drawing_pages", [])
    index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    if not (0 <= index < len(pages)):
        return
    _show_scheme2_source_page(window, pages[index])
    drawing = getattr(window, "scheme2_drawing_widget", None)
    preview = getattr(window, "quote_drawing_preview", None)
    canvas = getattr(preview, "canvas", None)
    if (preview is not None and canvas is not None
            and not any(worker.serial == preview.serial for worker in preview._workers)
            and (not canvas.isEnabled() or canvas.scene().sceneRect().isEmpty())):
        preview.load_page()
    if drawing is not None:
        drawing.show()
    if preview is not None:
        preview.show()


def _finish_scheme2_page_recognition(window, key, item):
    entry = _scheme2_page_entry(window, key)
    if entry is None:
        return
    builder = getattr(window, "_scheme2_candidate_builder", None)
    candidates = list(item.get("cabinet_candidates") or [])
    if not candidates and callable(builder):
        candidates = list(builder(item) or [])
    if not candidates:
        candidates = [item]
    _Scheme2PageRecognitionWorker._apply_source_context(item, entry)
    for candidate in candidates:
        _Scheme2PageRecognitionWorker._apply_source_context(candidate, entry)
        _confirm_scheme2_recognition(candidate, getattr(window, "_scheme2_specification_parser", None))
    entry["document"] = item
    entry["item"] = candidates[0]
    window.recognized_documents = [
        row for row in getattr(window, "recognized_documents", [])
        if not (isinstance(row, dict) and row.get("scheme2_page_key") == key)
    ] + [item]
    item["scheme2_page_key"] = key
    retained = [
        row for row in getattr(window, "recognized_drawings", [])
        if not (isinstance(row, dict) and row.get("scheme2_page_key") == key)
    ]
    for candidate in candidates:
        candidate["scheme2_page_key"] = key
    window.recognized_drawings = retained + candidates
    pages = getattr(window, "_scheme2_drawing_pages", [])
    index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    if (
        0 <= index < len(pages)
        and pages[index]["key"] == key
        and entry.get("state") is None
        and not getattr(window, "_scheme2_dirty", False)
    ):
        window.active_drawing = entry["item"]
        window._quote_drawing = entry["item"]
        window.scheme2_manual_fields.clear()
        window._apply_confirmed_drawing_to_quote(entry["item"])
        entry["state"] = _capture_scheme2_page_state(window)
        _set_dirty(window, False)
    _sync_scheme2_page_navigation(window)


def _confirm_scheme2_recognition(item, parser=None):
    """Make current-page recognition quote-ready without the retired review desk."""

    if not isinstance(item, dict):
        return item
    if item.get("error"):
        item["dimension_review_required"] = True
        item["dimension_recognition"] = {"schema_version": 1, "status": "failed", "candidates": [], "partial": {}}
    if "dimension_recognition" not in item:
        reconcile_recognition_dimensions(item, parser)
    if item.get("dimension_review_required"):
        item.update(review_status="needs_review", confirmed=False, verified=False,
                    manual_reviewed=False, manual_confirmation_checked=False)
        return item
    item["classification"] = "cabinet"
    item["review_status"] = "confirmed"
    item["confirmed"] = True
    item["verified"] = True
    item["manual_reviewed"] = True
    item["manual_confirmation_checked"] = True
    item["manual_reviewed_at"] = "scheme2-direct-recognition"
    item["remark_review_required"] = False
    return item


def _apply_recognized_attachments(window, item):
    """Display OCR attachment matches; existing quote resolution supplies prices."""

    if getattr(window, "_scheme2_attachments_manual", False):
        return
    text = str(item.get("raw_text") or item.get("text") or "")
    recommend = getattr(window, "recommend_attachment_names", None)
    names = list(recommend(text) or []) if callable(recommend) else []
    if not names:
        return
    window.recommended_attachments = names
    window.attachments = [
        {"item_name": name, "name": name, "quantity": 1, "recognized": True}
        for name in names
    ]
    refresh = getattr(window, "update_attachment_view", None)
    if callable(refresh):
        refresh()
    _refresh_scheme2_attachment_summary(window)


def _parse_scheme2_dimension_input(window, specification):
    parsed = parse_dimension_specification(specification, getattr(window, "_scheme2_specification_parser", None))
    if parsed is not None:
        return parsed
    # Preserve the existing ganged saver convention: hidden legacy controls
    # represent the first child, while the full split expression is retained.
    from ganged_cabinet_rules import parse_ganged_specification
    ganged = parse_ganged_specification(specification)
    if ganged is None:
        return None
    first = ganged["rows"][0]
    base = first.get("base_height_mm")
    return {"specification": ganged["specification"],
            "dimensions": [(first["width_mm"], first["height_mm"], first["depth_mm"])],
            "height_kind": "base" if base is not None else "single",
            "height_terms_mm": [first["height_mm"], base] if base is not None else []}


def _synchronize_active_drawing_confirmation(window):
    """Confirm the current Scheme-2 fields without the retired review workbench."""

    item = getattr(window, "active_drawing", None)
    if not isinstance(item, dict):
        return True
    specification = window.quote_spec_edit.text().strip()
    parser = getattr(window, "_scheme2_specification_parser", None)
    parsed = _parse_scheme2_dimension_input(window, specification)
    if parsed is None:
        return False
    item.update(parsed)
    manual = "dimensions" in getattr(window, "scheme2_manual_fields", set())
    previous = item.get("dimension_recognition") or {}
    item["dimension_recognition"] = {**previous, "status": "manual" if manual else "recognized",
                                     "current_specification": parsed["specification"]}
    if manual:
        item["ocr_confirmation_required"] = False
        item["dimension_source"] = "manual_quote_fields"
    item["dimension_review_required"] = False
    item["reviewed_remark"] = window.notes_text.toPlainText().strip()
    _confirm_scheme2_recognition(item, parser)
    window._quote_drawing = item
    return True


def _prepare_recognized_dimensions(window):
    """Reject unresolved drawing sizes before attachment lookup or quote calls."""
    item = getattr(window, "active_drawing", None)
    if not isinstance(item, dict):
        return True
    manual = "dimensions" in getattr(window, "scheme2_manual_fields", set())
    if not item.get("dimension_review_required") and not manual:
        return True
    control = window.quote_spec_edit
    parsed = _parse_scheme2_dimension_input(window, control.text())
    if manual and parsed is not None:
        controls = (window.width_spin, window.height_spin, window.depth_spin)
        values = parsed["dimensions"][0]
        if all(spin.minimum() <= value <= spin.maximum() for spin, value in zip(controls, values)):
            for spin, value in zip(controls, values):
                with QSignalBlocker(spin):
                    spin.setValue(value)
            ready = _synchronize_active_drawing_confirmation(window)
            if ready and getattr(window, "_scheme2_drawing_pages", None):
                _sync_scheme2_page_navigation(window)
            return ready
    QMessageBox.warning(window, "尺寸待核对", dimension_review_hint(item))
    control.setFocus()
    return False


def _fail_scheme2_page_recognition(window, key, message):
    entry = _scheme2_page_entry(window, key)
    if entry is not None:
        entry["error"] = str(message)
    active = getattr(window, "active_drawing", None)
    if isinstance(active, dict) and active.get("scheme2_page_key") == key and active.get("dimension_review_required"):
        evidence = active.get("dimension_recognition") or {}
        if evidence.get("status") == "pending":
            evidence["status"] = "failed"
    _sync_scheme2_page_navigation(window)


def _recognize_scheme2_page(window, entry):
    if entry.get("item") is not None or getattr(window, "_scheme2_page_worker", None) is not None:
        return
    worker = _Scheme2PageRecognitionWorker(window._scheme2_recognition_tools, entry, window)
    window._scheme2_page_worker = worker
    window._scheme2_recognition_key = entry["key"]
    epoch = getattr(window, "_scheme2_workspace_epoch", 0)
    def current():
        return epoch == getattr(window, "_scheme2_workspace_epoch", 0)
    def same_page(key):
        return current() and _scheme2_page_entry(window, key) is entry
    worker.succeeded.connect(lambda key, item: _finish_scheme2_page_recognition(window, key, item) if same_page(key) else None)
    worker.failed.connect(lambda key, message: _fail_scheme2_page_recognition(window, key, message) if same_page(key) else None)

    def finished():
        if getattr(window, "_scheme2_page_worker", None) is worker:
            window._scheme2_page_worker = None
            window._scheme2_recognition_key = None
        worker.deleteLater()
        if not current():
            return
        _sync_scheme2_page_navigation(window)
        QTimer.singleShot(0, lambda: _start_next_scheme2_recognition(window))

    worker.finished.connect(finished)
    _sync_scheme2_page_navigation(window)
    worker.start()


def _start_next_scheme2_recognition(window):
    if getattr(window, "_scheme2_page_worker", None) is not None:
        return
    pages = getattr(window, "_scheme2_drawing_pages", [])
    selected = getattr(window, "_scheme2_drawing_page_index", -1)
    ordered = [pages[selected], *pages[:selected], *pages[selected + 1:]] if 0 <= selected < len(pages) else pages
    entry = next(
        (
            candidate for candidate in ordered
            if candidate.get("item") is None and not candidate.get("error")
        ),
        None,
    )
    if entry is not None:
        _recognize_scheme2_page(window, entry)
    else:
        _sync_scheme2_page_navigation(window)


def _activate_scheme2_page(window, index):
    pages = getattr(window, "_scheme2_drawing_pages", [])
    if not 0 <= index < len(pages):
        return
    _restore_add_action(window)
    _save_current_scheme2_page(window)
    window._scheme2_drawing_page_index = index
    entry = pages[index]
    entry["visited"] = True
    _show_scheme2_source_page(window, entry)
    if entry.get("state") is not None:
        window.active_drawing = entry.get("item")
        window._quote_drawing = entry.get("item")
        _restore_scheme2_page_state(window, entry["state"])
        window.scheme2_recognition_status.setText(
            f"已恢复第 {entry['page_index'] + 1} 页的选型配置"
        )
    elif entry.get("item") is not None:
        window.scheme2_manual_fields.clear()
        window.active_drawing = entry["item"]
        window._quote_drawing = entry["item"]
        window._apply_confirmed_drawing_to_quote(entry["item"])
        entry["state"] = _capture_scheme2_page_state(window)
        _set_dirty(window, False)
    else:
        # A new page is visible before OCR finishes. Give it an unresolved
        # drawing context instead of leaving the previous page's size active.
        pending = {"scheme2_page_key": entry["key"], "specification": "", "dimensions": [],
                   "dimension_review_required": True,
                   "dimension_recognition": {"schema_version": 1, "status": "failed" if entry.get("error") else "pending", "candidates": [], "partial": {}}}
        _Scheme2PageRecognitionWorker._apply_source_context(pending, entry)
        window.active_drawing = window._quote_drawing = pending
        window.scheme2_manual_fields.clear()
        window.quote_spec_edit.clear()
        window.quote_spec_edit.setPlaceholderText("宽*深*高（mm）")
        window.quote_spec_edit.setToolTip(dimension_review_hint(pending))
        window.clear_quote_result()
        _mark_ai(window, "dimensions")
        _set_dirty(window, False)
    _sync_scheme2_page_navigation(window)


def _change_scheme2_page(window, delta):
    _activate_scheme2_page(window, int(getattr(window, "_scheme2_drawing_page_index", -1)) + int(delta))


def _import_scheme2_drawings(window, paths=None):
    if paths is None:
        paths, _selected_filter = QFileDialog.getOpenFileNames(
            window,
            "导入图纸",
            "",
            "图纸文件 (*.pdf *.dwg *.dxf *.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
        )
    accepted = list(window._scheme2_accept_paths(list(paths or [])))
    if not accepted:
        return
    window._scheme2_recognition_started_at = time.monotonic()
    timer = getattr(window, "_scheme2_recognition_elapsed_timer", None)
    if isinstance(timer, QTimer):
        timer.start()
    pages = getattr(window, "_scheme2_drawing_pages", [])
    had_pages = bool(pages)
    known = {entry["key"] for entry in pages}
    first_new = len(pages)
    for raw_path in accepted:
        source = str(Path(raw_path).resolve())
        try:
            if Path(source).suffix.lower() == ".pdf":
                reader = PdfReader(source)
                try:
                    page_count = len(reader.pages)
                finally:
                    reader.close()
            else:
                page_count = 1
        except Exception as error:
            QMessageBox.warning(window, "无法导入图纸", f"{Path(source).name}：{error}")
            continue
        for page_index in range(max(1, page_count)):
            key = f"{source.casefold()}#page={page_index + 1}"
            if key in known:
                continue
            pages.append({
                "key": key,
                "source_path": source,
                "page_index": page_index,
                "page_count": max(1, page_count),
                "item": None,
                "state": None,
                "_page_scan": PageScan(),
            })
            known.add(key)
    window._scheme2_drawing_pages = pages
    if len(pages) > first_new and not had_pages:
        _activate_scheme2_page(window, first_new)
    else:
        _sync_scheme2_page_navigation(window)
    _start_next_scheme2_recognition(window)


def _replace_current_scheme2_drawing(window):
    paths, _selected_filter = QFileDialog.getOpenFileNames(
        window, "替换当前图纸", "",
        "图纸文件 (*.pdf *.dwg *.dxf *.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
    )
    accepted = list(window._scheme2_accept_paths(list(paths or [])))
    pages = getattr(window, "_scheme2_drawing_pages", [])
    index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    if not accepted or not 0 <= index < len(pages):
        return
    source = str(Path(accepted[0]).resolve())
    pages[index] = {
        "key": f"{source.casefold()}#page=1", "source_path": source,
        "page_index": 0, "page_count": 1, "item": None, "state": None, "_page_scan": PageScan(),
    }
    window._scheme2_recognition_started_at = time.monotonic()
    timer = getattr(window, "_scheme2_recognition_elapsed_timer", None)
    if isinstance(timer, QTimer):
        timer.start()
    _activate_scheme2_page(window, index)
    _start_next_scheme2_recognition(window)


def _scheme2_group_title(text):
    label = QLabel(text)
    label.setObjectName("scheme2OptionGroupTitle")
    return label


def _clear_widget_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        child = item.layout()
        if child is not None:
            _clear_widget_layout(child)
        if widget is not None:
            widget.deleteLater()


DOOR_POSITION_LABELS = {'SINGLE': '单门', 'DOUBLE': '双门', 'PANEL': '后背板'}


def _fill_door_position_controls(window, front, rear, counts, saved=None, *, enabled=True):
    from layout_refresh import _allowed_door_combinations
    selected = door_positions_for_counts(*counts, saved)
    allowed = _allowed_door_combinations(window)
    with QSignalBlocker(front), QSignalBlocker(rear):
        front.setCurrentIndex(front.findData(selected[0]))
        rear.setCurrentIndex(rear.findData(selected[1]))
        for combo, values in ((front, ('SINGLE', 'DOUBLE')), (rear, ('PANEL', 'SINGLE', 'DOUBLE'))):
            for index, value in enumerate(values):
                options = [(value, r) for r in ('PANEL', 'SINGLE', 'DOUBLE')] if combo is front else [(selected[0], value)]
                combo.model().item(index).setEnabled(any(DOOR_POSITION_COUNTS.get(pair) in allowed for pair in options))
            combo.setEnabled(enabled and not getattr(window, '_quote_scheme_read_only', False)
                             and not getattr(window, '_scheme2_document_busy', False))
    return dict(front=selected[0], rear=selected[1])


def _new_door_position_controls(parent):
    front, rear = QComboBox(parent), QComboBox(parent)
    for value in ('SINGLE', 'DOUBLE'):
        front.addItem(DOOR_POSITION_LABELS[value], value)
    for value in ('PANEL', 'SINGLE', 'DOUBLE'):
        rear.addItem(DOOR_POSITION_LABELS[value], value)
    front.setAccessibleName('前门'); rear.setAccessibleName('后门')
    return front, rear


def _sync_door_position_controls(window):
    front, rear = getattr(window, 'front_door_combo', None), getattr(window, 'rear_door_combo', None)
    if front is None or rear is None:
        return
    enabled = window.single_door_combo.isEnabled() and window.double_door_combo.isEnabled()
    window._door_position = _fill_door_position_controls(window, front, rear, window.door_counts(),
        getattr(window, '_door_position', None), enabled=enabled)
    for controls in getattr(window, '_ganged_door_position_controls', []):
        for control in controls:
            control.setEnabled(not getattr(window, '_quote_scheme_read_only', False)
                               and not getattr(window, '_scheme2_document_busy', False))


class _DoorPositionEnabledFilter(QObject):
    def __init__(self, window):
        super().__init__(window); self.window = window

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.EnabledChange:
            _sync_door_position_controls(self.window)
        return False


def _door_position_changed(window, front, rear, row=None):
    from layout_refresh import _allowed_door_combinations, _mark_main_door_selection_manual, _ganged_door_changed
    if getattr(window, '_quote_scheme_read_only', False) or getattr(window, '_scheme2_document_busy', False):
        _sync_door_position_controls(window); return
    choice = front.currentData(), rear.currentData()
    counts = DOOR_POSITION_COUNTS.get(choice)
    if counts not in _allowed_door_combinations(window):
        _sync_door_position_controls(window); return
    saved = dict(front=choice[0], rear=choice[1])
    if row is None:
        if len(getattr(window, 'ganged_cabinets', [])) > 1:
            _sync_door_position_controls(window); return
        window._door_position = saved
        window.set_door_counts(*counts)
        _mark_main_door_selection_manual(window)
        window.door_counts_changed('single')
    else:
        rows = window.ganged_cabinets
        if not 0 <= row < len(rows): return
        rows[row]['door_position'] = saved
        if row == 0: window._door_position = saved
        table = window.ganged_cabinet_table
        for column, count in zip((2, 3), counts):
            legacy = table.cellWidget(row, column)
            with QSignalBlocker(legacy): legacy.setCurrentIndex(legacy.findData(count))
        _ganged_door_changed(window, row, 'single')
        QTimer.singleShot(0, lambda: _refresh_scheme2_ganged_ui(window))
    _set_dirty(window, True)
    _schedule_order_workspace_save(window)
    if hasattr(window, '_quote_scheme_save_timer'):
        from quote_scheme_center import _schedule_save
        _schedule_save(window)


def _refresh_scheme2_ganged_ui(window):
    _sync_door_position_controls(window)
    window._ganged_door_position_controls = []
    rows = [row for row in getattr(window, "ganged_cabinets", []) if isinstance(row, dict)]
    is_ganged = len(rows) > 1
    dimension_field = getattr(window, "scheme2_dimension_field", None)
    dimension_label = getattr(dimension_field, "_scheme2_label", None)
    if isinstance(dimension_label, QLabel):
        dimension_label.setVisible(is_ganged)
    dimensions_panel = getattr(window, "scheme2_ganged_dimensions", None)
    doors_panel = getattr(window, "scheme2_ganged_doors", None)
    regular_doors = getattr(window, "scheme2_regular_doors", None)
    if dimensions_panel is not None:
        dimensions_panel.setVisible(is_ganged)
    if doors_panel is not None:
        doors_panel.setVisible(is_ganged)
    if regular_doors is not None:
        regular_doors.setVisible(not is_ganged)
    if not is_ganged:
        return

    legacy_table = getattr(window, "ganged_cabinet_table", None)
    dimension_layout = dimensions_panel.layout()
    door_layout = doors_panel.layout()
    _clear_widget_layout(dimension_layout)
    _clear_widget_layout(door_layout)

    for index, row in enumerate(rows):
        size_text = ""
        if isinstance(legacy_table, QTableWidget):
            cell = legacy_table.item(index, 1)
            size_text = cell.text() if cell is not None else ""
        if not size_text:
            values = (row.get("width_mm"), row.get("depth_mm"), row.get("height_mm"))
            size_text = "*".join(f"{float(value):g}" for value in values if value is not None)
        size_row = QFrame()
        size_row.setObjectName("scheme2GangedRow")
        size_layout = QHBoxLayout(size_row)
        size_layout.setContentsMargins(0, 0, 0, 0)
        size_layout.setSpacing(10)
        size_label = QLabel(f"柜体 {index + 1}")
        size_label.setObjectName("scheme2GangedLabel")
        size_label.setFixedWidth(60)
        size_box = QFrame()
        size_box.setObjectName("scheme2GangedValue")
        size_box_layout = QHBoxLayout(size_box)
        size_box_layout.setContentsMargins(12, 0, 10, 0)
        size_box_layout.addWidget(QLabel(size_text), 1)
        ai = QLabel("AI ✓")
        ai.setObjectName("scheme2GangedAi")
        size_box_layout.addWidget(ai)
        size_layout.addWidget(size_label)
        size_layout.addWidget(size_box, 1)
        dimension_layout.addWidget(size_row)

        door_row = QFrame()
        door_row.setObjectName("scheme2GangedRow")
        door_row_layout = QHBoxLayout(door_row)
        door_row_layout.setContentsMargins(0, 0, 0, 0)
        door_row_layout.setSpacing(10)
        door_label = QLabel(f"柜体 {index + 1}")
        door_label.setObjectName("scheme2GangedLabel")
        door_label.setFixedWidth(60)
        door_row_layout.addWidget(door_label)
        front, rear = _new_door_position_controls(door_row)
        window._ganged_door_position_controls.append((front, rear))
        _fill_door_position_controls(window, front, rear,
            (row.get('single_door_count', 1), row.get('double_door_count', 0)), row.get('door_position'))
        for editor in (front, rear):
            editor.currentIndexChanged.connect(lambda _index, f=front, b=rear, r=index: _door_position_changed(window, f, b, r))
        for caption, editor in (("前门", front), ("后门", rear)):
            host = QFrame()
            host.setObjectName("scheme2DoorValue")
            host_layout = QHBoxLayout(host)
            host_layout.setContentsMargins(10, 0, 4, 0)
            host_layout.setSpacing(5)
            host_layout.addWidget(QLabel(caption))
            editor.view().setObjectName("scheme2OptionDropdown")
            host_layout.addWidget(editor, 1)
            door_row_layout.addWidget(host, 1)
        door_layout.addWidget(door_row)


def _mark_manual(window, key):
    window.scheme2_manual_fields.add(key)
    badge = window.scheme2_provenance_labels.get(key)
    if badge is not None:
        badge.setText("已改 ✎")
        badge.setObjectName("scheme2ProvenanceManual")
        shell = badge.parentWidget()
        if isinstance(shell, QFrame):
            shell.setProperty("provenanceState", "manual")
            shell.style().unpolish(shell)
            shell.style().polish(shell)
        badge.style().unpolish(badge)
        badge.style().polish(badge)


def _mark_ai(window, key):
    if key in window.scheme2_manual_fields:
        return
    badge = window.scheme2_provenance_labels.get(key)
    if badge is not None:
        drawing = getattr(window, "active_drawing", None)
        pending = key == "dimensions" and isinstance(drawing, dict) and drawing.get("dimension_review_required")
        badge.setText("待核对" if pending else "AI ✓")
        badge.setObjectName("scheme2ProvenancePending" if pending else "scheme2ProvenanceAi")
        badge.setToolTip(dimension_review_hint(drawing) if pending else "")
        shell = badge.parentWidget()
        if isinstance(shell, QFrame):
            shell.setProperty("provenanceState", "pending" if pending else "ai")
            shell.style().unpolish(shell)
            shell.style().polish(shell)
        badge.style().unpolish(badge)
        badge.style().polish(badge)


ATTACHMENT_CATEGORY_ORDER = (
    "侧板", "安装板", "安装附件", "底座", "照明灯/行程开关", "资料盒", "风机", "滤网",
    "门变形", "并柜件", "控制箱附件", "控制柜附件", "配置变形", "其他附件",
)
CONTROL_BOX_ATTACHMENT_PRODUCTS = frozenset(("JA", "JE", "JK", "JM"))
ATTACHMENT_OPTIONS = {
    "安装附件": ("固定立柱", "三排安装梁", "分段板", "绑线条"),
    "底座": ("固定底座", "活动底座"),
    "照明灯/行程开关": LIGHT_SWITCH_OPTIONS,
    "资料盒": ("A3资料盒", "A4资料盒"),
    "风机": (
        "KA1238HA2/B(卡固)", "KA1238DC/24V(卡固)", "KA1725HA2/B(卡固)",
        "KA1725DC/24V(卡固)", "KA2072HA2/B(卡固)", "KA1238HA2/B（国产）",
        "KA1238DC/24V（国产）",
        "KA1725HA2/B（国产）", "KA1725DC/24V（国产）", "KA2072HA2/B（国产）",
        "SG22060HA2/220V（国产）",
        "KA22060HA2B/220V（卡固）",
    ),
    "滤网": (
        "过滤网FU-9803A(卡固)", "过滤网FU-9804A(卡固)", "过滤网FU-9805A(卡固)",
        "过滤网FU-9806A(卡固)", "过滤网FU-9803A（国产）", "过滤网FU-9804A（国产）",
        "过滤网FU-9805A（国产）", "过滤网FU-9806A（国产）",
    ),
    "门变形": (
        "JA、JE单开门改为双开门", "JS、JP单开门改为上下门", "JS、JP单开门改为双开门",
        "JS、JP后背板改为单开门", "JS、JP后背板改为双开门", "JA、JE箱小方锁改为搭扣锁（1把）",
        "JA、JE顶部加吊环（2个）", "平面锁改为MS830锁",
    ),
    "控制箱附件": ("内门", "JK安装板", "玻璃门", "壁挂件", "重型壁挂件", "防雨顶"),
    "控制柜附件": ("内门", "电脑托盘", "通风顶罩", "玻璃门", "门限位器", "防雨顶", "无孔承板", "有孔承板"),
    "配置变形": (
        "填充安装板", "接地线-黄绿线", "接地线-编织带", "福马轮", "丝印",
        "外部眉头（柜体顶板上方）", "网版", "进线胶圈（含安装）",
    ),
    "其他附件": ("侧门", "隔板", "铜排", "门加强筋"),
}


def _catalog_other_attachment_names(catalog, product_code="", material_code=""):
    """Supplement the name-only picker; leave specialist matching unchanged."""
    product = str(product_code or "").strip().upper()
    material = str(material_code or "").strip().upper()
    names = []
    for row in catalog or []:
        if not isinstance(row, dict) or row.get("is_active") is False:
            continue
        category = str(row.get("category_level1") or row.get("attachment_category") or "").strip()
        name = str(row.get("item_name") or "").strip()
        if category != "其他附件" or not name:
            continue
        rules = row.get("rules") or []
        if rules and not any(
            isinstance(rule, dict)
            and (not rule.get("products") or product in rule["products"])
            and (not rule.get("materials") or material in rule["materials"])
            for rule in rules
        ):
            continue
        if name not in names:
            names.append(name)
    return names


def _current_product_code(window):
    combo = getattr(window, "product_combo", None)
    if not isinstance(combo, QComboBox):
        return ""
    values = (combo.currentData(), combo.currentText())
    for value in values:
        if isinstance(value, dict):
            value = value.get("product_code") or value.get("code") or value.get("model_code") or ""
        text = str(value or "").strip().upper()
        for code in ("JP", "JS", "JK", "JA", "JE", "JM", "JC"):
            if text == code or text.startswith(code + " ") or text.startswith(code + "-"):
                return code
    return ""


def _stamp_selected_product(window, item):
    """Snapshot the option-page selection used by the cost table."""
    combo = getattr(window, "product_combo", None)
    if not isinstance(item, dict) or not isinstance(combo, QComboBox):
        return
    code = _current_product_code(window)
    name = combo.currentText().strip()
    if code:
        item["scheme2_selected_product_code"] = code
        item["scheme2_selected_product_name"] = name or code


class _SchemeAttachmentHeader(QFrame):
    def __init__(self, dialog):
        super().__init__(dialog)
        self._dialog = dialog
        self._drag_offset = None
        self.setObjectName("scheme2AttachmentHeader")
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self._dialog.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._dialog.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class _SchemeAttachmentCombo(QComboBox):
    selectionChanged = Signal()

    _CHIP_HEIGHT = 24
    _CHIP_GAP = 5
    _CHIP_HORIZONTAL_PADDING = 9
    _CHIP_CLOSE_WIDTH = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self._selected_rows = set()
        self._keep_popup_open = False
        self._pressed_popup_row = -1
        self._chip_hit_rects = {}
        self.view().viewport().installEventFilter(self)

    def hidePopup(self):
        if self._keep_popup_open:
            return
        super().hidePopup()

    def showPopup(self):
        super().showPopup()
        # Search hides options in the view, never rebuilds the selection model.
        # A previously selected (now hidden) row must not anchor the popup.
        view = self.view()
        if view.isRowHidden(self.currentIndex()):
            first = next((row for row in range(1, self.count()) if not view.isRowHidden(row)), 0)
            index = self.model().index(first, 0)
            view.setCurrentIndex(index)
            view.scrollTo(index)

    def is_row_selected(self, row):
        return row in self._selected_rows

    def selected_texts(self):
        return [self.itemText(row) for row in sorted(self._selected_rows)]

    def display_text(self):
        return "\n".join(self.selected_texts()) or self.itemText(0)

    def set_selected_texts(self, values):
        wanted = {str(value).strip() for value in values if str(value).strip()}
        self._selected_rows = {
            row for row in range(1, self.count()) if self.itemText(row) in wanted
        }
        self._sync_current_row()

    def clear_selection(self):
        if not self._selected_rows:
            self.setCurrentIndex(0)
            return
        self._selected_rows.clear()
        self._sync_current_row()
        self.selectionChanged.emit()

    def toggle_row(self, row):
        if row <= 0:
            self._selected_rows.clear()
        elif row in self._selected_rows:
            self._selected_rows.remove(row)
        else:
            self._selected_rows.add(row)
        self._sync_current_row(row)
        self.selectionChanged.emit()

    def _sync_current_row(self, preferred=None):
        if preferred in self._selected_rows:
            target = preferred
        elif self._selected_rows:
            target = min(self._selected_rows)
        else:
            target = 0
        blocker = QSignalBlocker(self)
        self.setCurrentIndex(target)
        del blocker
        self.setToolTip("、".join(self.selected_texts()))
        self.setAccessibleDescription(self.toolTip())
        self._update_display_height()
        self.updateGeometry()
        self.view().viewport().update()
        self.update()

    def eventFilter(self, watched, event):
        if watched is self.view().viewport():
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                index = self.view().indexAt(event.position().toPoint())
                self._pressed_popup_row = index.row() if index.isValid() else -1
                if index.isValid():
                    self._keep_popup_open = True
                    self.view().setCurrentIndex(index)
                    self.toggle_row(index.row())
                return True
            if (
                event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._pressed_popup_row = -1
                QTimer.singleShot(0, self._release_popup_guard)
                return True
            if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
            ):
                index = self.view().currentIndex()
                if index.isValid():
                    self.toggle_row(index.row())
                return True
        return super().eventFilter(watched, event)

    def _release_popup_guard(self):
        self._keep_popup_open = False

    def _chip_layout(self, width=None):
        available_width = max(40, int(width if width is not None else self.width()) - 40)
        metrics = self.fontMetrics()
        x = 7
        y = 6
        right = 7 + available_width
        placements = []
        for row in sorted(self._selected_rows):
            chip_width = metrics.horizontalAdvance(self.itemText(row)) + (
                self._CHIP_HORIZONTAL_PADDING * 2 + self._CHIP_CLOSE_WIDTH
            )
            chip_width = min(chip_width, available_width)
            if placements and x + chip_width > right:
                x = 7
                y += self._CHIP_HEIGHT + self._CHIP_GAP
            rect = QRect(x, y, chip_width, self._CHIP_HEIGHT)
            placements.append((row, rect))
            x += chip_width + self._CHIP_GAP
        required_height = y + self._CHIP_HEIGHT + 6 if placements else 36
        return placements, max(36, required_height)

    def _update_display_height(self):
        _placements, height = self._chip_layout()
        self.setMinimumHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_display_height()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.view().isVisible():
                option = QStyleOptionComboBox()
                self.initStyleOption(option)
                arrow_rect = self.style().subControlRect(
                    QStyle.ComplexControl.CC_ComboBox,
                    option,
                    QStyle.SubControl.SC_ComboBoxArrow,
                    self,
                )
                if arrow_rect.contains(event.position().toPoint()):
                    self._keep_popup_open = False
                    super().hidePopup()
                    event.accept()
                    return
            for row, rect in self._chip_hit_rects.items():
                if rect.contains(event.position().toPoint()):
                    self.toggle_row(row)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = ""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option, painter, self)
        self.style().drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option, painter, self)
        text_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        ).adjusted(3, 3, -3, -3)
        self._chip_hit_rects = {}
        placements, _height = self._chip_layout()
        if placements:
            for row, chip_rect in placements:
                chip_rect = chip_rect.intersected(text_rect.adjusted(-3, -3, 3, 3))
                self._chip_hit_rects[row] = chip_rect
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#E6F1FB" if self.isEnabled() else "#EEF1F4"))
                painter.drawRoundedRect(chip_rect, 5, 5)
                painter.setPen(QColor("#2563EB" if self.isEnabled() else "#8A8A86"))
                painter.drawText(
                    chip_rect.adjusted(self._CHIP_HORIZONTAL_PADDING, 0, -self._CHIP_CLOSE_WIDTH, 0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    self.itemText(row),
                )
                painter.drawText(
                    chip_rect.adjusted(chip_rect.width() - self._CHIP_CLOSE_WIDTH - 4, 0, -4, 0),
                    Qt.AlignmentFlag.AlignCenter,
                    "×",
                )
        else:
            painter.setPen(QColor("#8A8A86"))
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.itemText(0),
            )


def _style_attachment_add_row(frame, button):
    """Shared, spacious secondary action for both attachment picker paths."""
    from dialog_style import DIALOG_COLORS, DIALOG_METRICS
    colors, metrics = DIALOG_COLORS, ATTACHMENT_ADD_METRICS
    frame.setObjectName("scheme2CustomAttachmentCard")
    frame.layout().setContentsMargins(metrics["row_inset_x"], metrics["row_inset_y"],
                                     metrics["row_inset_x"], metrics["row_inset_y"])
    frame.setMinimumHeight(metrics["button_height"] + 2 * metrics["row_inset_y"])
    frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    frame.setStyleSheet(f"QFrame#scheme2CustomAttachmentCard {{ background:{colors['background']}; border:0; }}")
    button.setObjectName("scheme2AddAttachment")
    button.setAutoDefault(False)
    button.setFixedHeight(metrics["button_height"])
    button.setStyleSheet(f"""
QPushButton#scheme2AddAttachment {{ background:{colors['selected']}; color:{colors['selected_text']};
    border:1px solid {colors['border']}; border-radius:{DIALOG_METRICS['button_radius']}px;
    min-height:{metrics['button_height']-2}px; max-height:{metrics['button_height']-2}px;
    padding:0 {DIALOG_METRICS['button_inset']}px; }}
QPushButton#scheme2AddAttachment:hover {{ background:{colors['hover']}; }}
QPushButton#scheme2AddAttachment:pressed {{ background:{colors['selected']}; }}
QPushButton#scheme2AddAttachment:focus {{ border-color:{colors['focus']}; }}
QPushButton#scheme2AddAttachment:disabled {{ color:{colors['disabled']}; background:{colors['scroll_track']}; }}
""")


class _SchemeAttachmentDialog(QDialog):
    """Price-free attachment picker matching the approved scheme."""

    def __init__(self, selected, product_code, parent=None, door_counts=None):
        super().__init__(parent)
        self._catalog_owner = parent
        self._catalog_worker = None
        self._catalog_closed = False
        self.finished.connect(lambda *_: setattr(self, "_catalog_closed", True))
        product_getter = getattr(parent, "selected_product_code", None)
        self._catalog_product = product_getter() if callable(product_getter) else product_code
        material_combo = getattr(parent, "material_combo", None)
        self._catalog_material = material_combo.currentData() if isinstance(material_combo, QComboBox) else ""
        catalog_names = _catalog_other_attachment_names(
            getattr(parent, "_attachment_catalog_cache", []), self._catalog_product, self._catalog_material)
        self.setObjectName("scheme2AttachmentOverlay")
        self.setWindowTitle("附件选择")
        self.setModal(False)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.category_names = []
        self.category_checks = {}
        self.category_combos = {}
        self.direct_checks = {}
        self.category_cards = {}
        self.custom_rows = [dict(item) for item in selected if isinstance(item, dict) and item.get("custom")]
        selected_pairs = set()
        legacy_selected_names = set()
        for item in selected:
            if not isinstance(item, dict):
                continue
            name = str(item.get("item_name") or item.get("name") or "").strip()
            category = str(item.get("category_level1") or item.get("attachment_category") or "").strip()
            if category:
                selected_pairs.add((category, name))
            elif name:
                legacy_selected_names.add(name)
        retained_other_names = [name for category, name in selected_pairs if category == "其他附件"]

        default_door_transformations = set()
        if door_counts is not None and not attachment_names_manual_only(self):
            try:
                default_door_transformations.update(
                    door_transformation_default_names(product_code, *door_counts)
                )
            except (TypeError, ValueError):
                pass

        def is_selected(category, name):
            return (
                (category, name) in selected_pairs
                or name in legacy_selected_names
                or (category == "门变形" and name in default_door_transformations)
            )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = _SchemeAttachmentHeader(self)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 9, 8, 9)
        title = QLabel("选择附件")
        title.setObjectName("scheme2AttachmentTitle")
        close_button = QToolButton()
        close_button.setObjectName("scheme2AttachmentClose")
        close_button.setText("×")
        close_button.setAccessibleName("关闭附件选择")
        close_button.setFixedSize(28, 28)
        close_button.setCursor(Qt.CursorShape.ArrowCursor)
        close_button.clicked.connect(self.reject)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(close_button)
        root.addWidget(header)

        from dialog_style import DIALOG_COLORS, DIALOG_METRICS
        search_bar = QFrame()
        search_bar.setObjectName("scheme2AttachmentSearchBar")
        search_layout = QHBoxLayout(search_bar)
        search_layout.setContentsMargins(DIALOG_METRICS['button_inset'], DIALOG_METRICS['spacing'],
                                        DIALOG_METRICS['button_inset'], DIALOG_METRICS['spacing'])
        search_bar.setStyleSheet(f"QFrame#scheme2AttachmentSearchBar {{ background:{DIALOG_COLORS['background']}; border:0; }}")
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("scheme2AttachmentSearch")
        self.search_edit.setPlaceholderText("搜索附件名称、型号或分类")
        self.search_edit.setAccessibleName("搜索附件")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedHeight(ATTACHMENT_SEARCH_HEIGHT)
        self.search_edit.setStyleSheet(f"""
QLineEdit#scheme2AttachmentSearch {{ background:{DIALOG_COLORS['background']}; color:{DIALOG_COLORS['text']};
    border:1px solid {DIALOG_COLORS['border']}; border-radius:{DIALOG_METRICS['button_radius']}px;
    padding:0 {DIALOG_METRICS['button_inset']}px; }}
QLineEdit#scheme2AttachmentSearch:focus {{ border-color:{DIALOG_COLORS['focus']}; }}
""")
        self.search_edit.installEventFilter(self)
        search_layout.addWidget(self.search_edit)
        self.catalog_refresh_button = QPushButton("刷新附件目录")
        self.catalog_refresh_button.setObjectName("scheme2SecondaryAction")
        self.catalog_refresh_button.setFixedHeight(ATTACHMENT_SEARCH_HEIGHT)
        self.catalog_refresh_button.setAutoDefault(False)
        self.catalog_refresh_button.setEnabled(callable(getattr(parent, "base_url", None)))
        self.catalog_refresh_button.clicked.connect(self.reload_catalog)
        search_layout.addWidget(self.catalog_refresh_button)
        root.addWidget(search_bar)
        self.catalog_status = QLabel("打开时读取附件目录；刷新不改变已选附件。")
        self.catalog_status.setObjectName("scheme2AttachmentHint")
        self.catalog_status.setWordWrap(True)
        root.addWidget(self.catalog_status)
        scroll = QScrollArea()
        scroll.setObjectName("scheme2AttachmentScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("scheme2AttachmentContent")
        cards = QVBoxLayout(content)
        cards.setContentsMargins(10, 8, 10, 8)
        cards.setSpacing(6)

        for category in ATTACHMENT_CATEGORY_ORDER:
            if category == "侧板" and product_code not in {"JP", "standalone_attachment"}:
                continue
            if category == "控制箱附件" and product_code not in CONTROL_BOX_ATTACHMENT_PRODUCTS and product_code != 'standalone_attachment':
                continue
            if category == "控制柜附件" and product_code not in {"JS", "JP", "JM", "standalone_attachment"}:
                continue
            options = list(ATTACHMENT_OPTIONS.get(category, ()))
            if category == "其他附件":
                options = list(dict.fromkeys(options + catalog_names + retained_other_names))
            if category == "控制箱附件" and product_code not in {"JK", "standalone_attachment"}:
                options = [name for name in options if name != "JK安装板"]
            self.category_names.append(category)
            card = QFrame()
            card.setObjectName("scheme2AttachmentCategory")
            card.setProperty("categoryName", category)
            self.category_cards[category] = card
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 7, 10, 8)
            card_layout.setSpacing(6)
            if not options:
                check = QCheckBox(category)
                check.setObjectName("scheme2AttachmentDirect")
                check.setChecked(is_selected(category, category))
                self.direct_checks[category] = check
                card_layout.addWidget(check)
            else:
                category_check = QCheckBox(category)
                category_check.setObjectName("scheme2AttachmentCategoryCheck")
                combo = _SchemeAttachmentCombo()
                combo.setObjectName("scheme2AttachmentCombo")
                combo.addItem("未选择")
                combo.addItems(options)
                combo.setMaxVisibleItems(min(6, combo.count()))
                combo.view().setObjectName("scheme2AttachmentDropdown")
                combo.view().setMouseTracking(True)
                combo.view().setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                combo.view().setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                combo._scheme2_item_delegate = _SchemeComboItemDelegate(combo)
                combo.view().setItemDelegate(combo._scheme2_item_delegate)
                combo._scheme2_popup_filter = _DropdownPopupStateFilter(combo, card)
                combo.view().installEventFilter(combo._scheme2_popup_filter)
                selected_names = [name for name in options if is_selected(category, name)]
                combo.set_selected_texts(selected_names)
                category_check.setChecked(bool(selected_names))
                combo.setEnabled(True)

                def toggle_category(enabled, selector=combo):
                    if not enabled:
                        selector.clear_selection()

                def sync_category(category_toggle=category_check, selector=combo):
                    has_selection = bool(selector.selected_texts())
                    if category_toggle.isChecked() != has_selection:
                        category_toggle.setChecked(has_selection)

                category_check.toggled.connect(toggle_category)
                combo.selectionChanged.connect(sync_category)
                self.category_checks[category] = category_check
                self.category_combos[category] = combo
                card_layout.addWidget(category_check)
                card_layout.addWidget(combo)
            cards.addWidget(card)
        self.search_empty = QLabel("未找到匹配附件，请更换关键词。")
        self.search_empty.setObjectName("scheme2AttachmentSearchEmpty")
        self.search_empty.setWordWrap(True)
        self.search_empty.hide()
        cards.addWidget(self.search_empty)
        custom_card = QFrame()
        custom_layout = QHBoxLayout(custom_card)
        custom_toggle = QPushButton("＋ 新增附件")
        _style_attachment_add_row(custom_card, custom_toggle)
        custom_name = QLineEdit()
        custom_name.setObjectName("scheme2CustomAttachmentName")
        custom_name.setPlaceholderText("请输入附件名称")
        custom_add = QPushButton("添加")
        custom_add.setObjectName("scheme2CustomAttachmentConfirm")
        custom_cancel = QPushButton("取消")
        custom_cancel.setObjectName("scheme2CustomAttachmentCancel")
        for widget in (custom_name, custom_add, custom_cancel):
            widget.hide()
        custom_layout.addWidget(custom_toggle)
        custom_layout.addWidget(custom_name, 1)
        custom_layout.addWidget(custom_add)
        custom_layout.addWidget(custom_cancel)

        def show_custom_input():
            custom_toggle.hide()
            for widget in (custom_name, custom_add, custom_cancel):
                widget.show()
            custom_name.setFocus()

        def cancel_custom_input():
            custom_name.clear()
            for widget in (custom_name, custom_add, custom_cancel):
                widget.hide()
            custom_toggle.show()

        def add_custom():
            name = custom_name.text().strip()
            if not name:
                return
            self.custom_rows.append({
                "item_name": name, "name": name, "category_level1": "其他附件",
                "attachment_category": "其他附件", "quantity": 1,
                "matched_price": 0, "formula_amount": 0, "quick_amount": 0, "custom": True,
            })
            custom_toggle.setText(f"＋ 新增附件（已新增 {len(self.custom_rows)} 项）")
            cancel_custom_input()

        custom_toggle.clicked.connect(show_custom_input)
        custom_add.clicked.connect(add_custom)
        custom_cancel.clicked.connect(cancel_custom_input)
        custom_name.returnPressed.connect(add_custom)
        cards.addWidget(custom_card)
        cards.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.setObjectName("scheme2AttachmentActions")
        confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        confirm.setText("确认选择")
        confirm.setObjectName("scheme2PrimaryAction")
        cancel.setText("取消")
        cancel.setObjectName("scheme2AttachmentCancel")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.search_edit.textChanged.connect(self._filter_attachments)

    def reload_catalog(self):
        """Read the current public catalogue without repricing any selection."""
        owner = self._catalog_owner
        worker_class = getattr(owner, "_scheme2_api_worker_class", None)
        if self._catalog_worker is not None or self._catalog_closed:
            return
        if not callable(worker_class) or not callable(getattr(owner, "base_url", None)):
            self.catalog_status.setText("附件目录暂不可读取；现有选择已保留。")
            return
        from name_login import identity_epoch, window_is_current
        from shiboken6 import isValid
        epoch = identity_epoch()
        url = str(owner.base_url()).split("/api/", 1)[0].rstrip("/") + "/api/attachments/catalog?v=2"
        worker = worker_class(url, {}, owner, method="GET")
        self._catalog_worker = worker
        workers = getattr(owner, "_scheme2_attachment_name_workers", set())
        owner._scheme2_attachment_name_workers = workers
        workers.add(worker)
        self.catalog_refresh_button.setEnabled(False)
        self.catalog_status.setText("正在读取附件目录；当前勾选已保留…")

        def current():
            return (isValid(self) and not self._catalog_closed and isValid(owner)
                    and window_is_current(owner, epoch))

        def failed(_message):
            if current():
                self.catalog_status.setText("附件目录读取失败，请检查连接或重新登录后重试；现有选择已保留。")

        def loaded(body):
            if not current():
                return
            if not isinstance(body, dict) or not isinstance(body.get("items"), list) or not body.get("data_version"):
                failed("invalid catalogue")
                return
            catalog = [{**deepcopy(row), "catalog_version": body["data_version"]}
                       for row in body["items"] if isinstance(row, dict)]
            owner._attachment_catalog_cache = catalog
            combo = self.category_combos["其他附件"]
            selected = combo.selected_texts()
            names = _catalog_other_attachment_names(catalog, self._catalog_product, self._catalog_material)
            options = list(dict.fromkeys(list(ATTACHMENT_OPTIONS["其他附件"]) + names + selected))
            blocker = QSignalBlocker(combo)
            combo.clear()
            combo.addItem("未选择")
            combo.addItems(options)
            combo.set_selected_texts(selected)
            combo.setMaxVisibleItems(min(6, combo.count()))
            del blocker
            self._filter_attachments(self.search_edit.text())
            self.catalog_status.setText("附件目录已刷新；现有选择未改动。")

        def done():
            workers.discard(worker)
            if isValid(self):
                self._catalog_worker = None
                self.catalog_refresh_button.setEnabled(not self._catalog_closed)
            worker.deleteLater()

        worker.succeeded.connect(loaded)
        worker.failed.connect(failed)
        worker.finished.connect(done)
        worker.start()

    def eventFilter(self, watched, event):
        if (watched is self.search_edit and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            event.accept()  # Searching must not trigger the dialog's default Confirm action.
            return True
        return super().eventFilter(watched, event)

    def _filter_attachments(self, text):
        def normalize(value):
            return unicodedata.normalize("NFKC", str(value)).casefold()
        tokens = normalize(text).split()
        visible = 0
        for category, card in self.category_cards.items():
            combo = self.category_combos.get(category)
            names = [category] if combo is None else [combo.itemText(row) for row in range(1, combo.count())]
            matches = [all(token in normalize(name) for token in tokens) for name in names]
            if normalize(text).strip() == normalize(category) or not any(matches):
                matches = [all(token in normalize(category + " " + name) for token in tokens) for name in names]
            found = any(matches)
            card.setVisible(found)
            visible += found
            if combo is not None:
                for row, matched in enumerate(matches, 1):
                    combo.view().setRowHidden(row, not matched)
        self.search_empty.setVisible(bool(tokens) and not visible)
        scroll = self.findChild(QScrollArea, "scheme2AttachmentScroll")
        if scroll is not None:
            scroll.verticalScrollBar().setValue(0)

    def collect_attachments(self):
        selected = []
        for category, check in self.direct_checks.items():
            if check.isChecked():
                selected.append({
                    "item_name": category,
                    "name": category,
                    "category_level1": category,
                    "attachment_category": category,
                    "quantity": 1,
                })
        for category, combo in self.category_combos.items():
            check = self.category_checks[category]
            names = combo.selected_texts() if check.isChecked() else []
            for name in names:
                selected.append({
                    "item_name": name,
                    "name": name,
                    "category_level1": category,
                    "category_level2": name,
                    "attachment_category": category,
                    "quantity": 1,
                })
        selected.extend(dict(item) for item in self.custom_rows)
        return selected


def _open_legacy_attachment_overlay(window, dialog_class, anchor):
    current = getattr(window, "_scheme2_attachment_overlay", None)
    if current is not None:
        try:
            current.raise_()
            current.show()
            return
        except RuntimeError:
            window._scheme2_attachment_overlay = None
    dimensions = tuple(
        float(getattr(window, name).value())
        for name in ("width_spin", "height_spin", "depth_spin")
    )
    base_url = getattr(window, "base_url", lambda: "")()
    dialog = dialog_class(
        [dict(item) for item in getattr(window, "attachments", []) if isinstance(item, dict)],
        api_url=base_url,
        parent=window,
        target_dimensions=dimensions,
    )
    dialog.setWindowTitle("附件选择")
    title_label = None
    for label in dialog.findChildren(QLabel):
        text = label.text().strip()
        if "附件价格清单" in text:
            label.setText("附件选择")
            title_label = label
        elif "单价和数量" in text or "价格" in text and "已选择" in text:
            label.setText("已选择附件；单击附件行可选中，数量可双击修改。")
    for button in dialog.findChildren(QPushButton):
        text = button.text().strip()
        if "附件库" in text or "重新读取价格" in text:
            button.hide()
        elif text == "确认选择":
            button.setText("确认选择")
    root_layout = dialog.layout()
    if title_label is not None and root_layout is not None:
        root_layout.removeWidget(title_label)
        title_label.setObjectName("scheme2AttachmentTitle")
        title_label.setStyleSheet("")
        title_bar = QFrame(dialog)
        title_bar.setObjectName("scheme2AttachmentHeader")
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 8, 8, 8)
        title_layout.addWidget(title_label)
        title_layout.addStretch(1)
        close_button = QToolButton(title_bar)
        close_button.setObjectName("scheme2AttachmentClose")
        close_button.setText("×")
        close_button.setAccessibleName("关闭附件选择")
        close_button.setFixedSize(28, 28)
        close_button.clicked.connect(dialog.reject)
        title_layout.addWidget(close_button)
        root_layout.insertWidget(0, title_bar)
    button_box = dialog.findChild(QDialogButtonBox)
    if isinstance(button_box, QDialogButtonBox):
        confirm_button = button_box.button(QDialogButtonBox.StandardButton.Ok)
        cancel_button = button_box.button(QDialogButtonBox.StandardButton.Cancel)
        if confirm_button is not None:
            confirm_button.setObjectName("scheme2PrimaryAction")
        if cancel_button is not None:
            cancel_button.setObjectName("scheme2AttachmentCancel")
        try:
            button_box.accepted.disconnect()
        except RuntimeError:
            pass
        button_box.accepted.connect(dialog.accept)
    table = getattr(dialog, "table", None)
    if isinstance(table, QTableWidget):
        for column in range(table.columnCount()):
            header = table.horizontalHeaderItem(column)
            text = header.text() if header is not None else ""
            if "价格" in text or "单价" in text or "金额" in text:
                table.setColumnHidden(column, True)
    catalog_hint = getattr(dialog, "catalog_hint", None)
    if isinstance(catalog_hint, QLabel):
        catalog_hint.hide()
    selection_frame = getattr(dialog, "selection_status_frame", None)
    if isinstance(selection_frame, QFrame):
        selection_frame.hide()
    preview_timer = getattr(dialog, "_v2_timer", None)
    if isinstance(preview_timer, QTimer):
        preview_timer.stop()
        try:
            preview_timer.timeout.disconnect()
        except RuntimeError:
            pass

    panel = getattr(dialog, "category_panel", None)
    if isinstance(panel, QFrame):
        panel.setStyleSheet(
            "QFrame#attachmentCategoryBar{background:#fff;border:0;border-left:2px solid #85B7EB;}"
            "QLabel#attachmentCategoryTitle{color:#185FA5;font-weight:600;}"
            "QScrollArea#attachmentCategoryScroll{background:#fff;border:0;}"
            "QPushButton#attachmentCategoryBack{background:transparent;border:0;color:#185FA5;text-align:left;}"
            "QFrame#attachmentCategoryCardShell{background:#fff;border:1px solid rgba(0,0,0,.12);border-radius:7px;}"
            "QPushButton#attachmentCategoryCard{background:#fff;border:0;color:#1C1C1E;padding:7px 9px;text-align:left;}"
            "QPushButton#attachmentCategoryCard:hover{background:#E6F1FB;}"
            "QPushButton#attachmentQuickMatch,QPushButton#attachmentQuickMatchCancelled{background:#F6F7F9;color:#5F5E5A;border:0;padding:6px 8px;text-align:left;}"
            "QPushButton#attachmentQuickMatchSelected,QPushButton#attachmentQuickMatchManual,QPushButton#attachmentManualSelection{background:#EAF3DE;color:#3B6D11;border:0;padding:6px 8px;text-align:left;}"
        )
        hint = QLabel("勾选分类后选择附件；带 ▾ 的分类有可选项", panel)
        hint.setObjectName("scheme2AttachmentHint")
        hint.setWordWrap(True)
        panel.layout().insertWidget(1, hint)

    def restyle_categories():
        content = getattr(dialog, "category_scroll_content", None)
        if content is None:
            return
        search = getattr(dialog, "search_edit", None)
        if isinstance(search, QLineEdit):
            search.hide()
        breadcrumb = getattr(dialog, "category_breadcrumb", None)
        if isinstance(breadcrumb, QLabel):
            breadcrumb.setVisible(bool(getattr(dialog, "category_selection", [])))
        selected_categories = {
            str(item.get("category_level1") or item.get("attachment_category") or "").strip()
            for item in getattr(dialog, "attachments", []) if isinstance(item, dict)
        }
        for button in content.findChildren(QPushButton, "attachmentCategoryCard"):
            value = str(button.property("attachmentCategoryValue") or "").strip()
            if button.property("rootLevelCard"):
                lines = [part.strip() for part in button.text().splitlines() if part.strip()]
                count = next((part for part in reversed(lines) if "项" in part), "")
                mark = "☑" if value in selected_categories else "☐"
                button.setText(f"{mark} {value}\n▾ 选择具体附件" + (f"（{count}）" if count else ""))
                shell = button.parentWidget()
                layout = shell.layout() if shell is not None else None
                if isinstance(layout, QBoxLayout):
                    layout.setDirection(QBoxLayout.Direction.TopToBottom)
                button.setMinimumHeight(50)
            else:
                button.setMinimumHeight(42)
            if not button.property("scheme2RestyleConnected"):
                button.setProperty("scheme2RestyleConnected", True)
                button.clicked.connect(lambda: QTimer.singleShot(0, restyle_categories))
        back = getattr(dialog, "category_back_button", None)
        if isinstance(back, QPushButton) and not back.property("scheme2RestyleConnected"):
            back.setProperty("scheme2RestyleConnected", True)
            back.clicked.connect(lambda: QTimer.singleShot(0, restyle_categories))

    worker = getattr(dialog, "_v2_catalog_worker", None)
    if worker is not None and hasattr(worker, "succeeded"):
        worker.succeeded.connect(lambda *_: QTimer.singleShot(0, restyle_categories))
    QTimer.singleShot(0, restyle_categories)
    custom_rows = []
    custom_frame = QFrame()
    custom_layout = QHBoxLayout(custom_frame)
    custom_toggle = QPushButton("＋ 新增附件")
    _style_attachment_add_row(custom_frame, custom_toggle)
    custom_name = QLineEdit()
    custom_name.setPlaceholderText("请输入附件名称")
    custom_add = QPushButton("添加")
    custom_cancel = QToolButton()
    custom_cancel.setText("取消")
    custom_cancel.setObjectName("scheme2AttachmentInlineCancel")
    custom_name.hide()
    custom_add.hide()
    custom_cancel.hide()
    custom_layout.addWidget(custom_toggle)
    custom_layout.addWidget(custom_name, 1)
    custom_layout.addWidget(custom_add)
    custom_layout.addWidget(custom_cancel)
    if dialog.layout() is not None:
        dialog.layout().insertWidget(max(0, dialog.layout().count() - 1), custom_frame)

    def show_custom_input():
        custom_toggle.hide()
        custom_name.show()
        custom_add.show()
        custom_cancel.show()
        custom_name.setFocus()

    def cancel_custom_input():
        custom_name.clear()
        custom_name.hide()
        custom_add.hide()
        custom_cancel.hide()
        custom_toggle.show()

    def add_custom():
        name = custom_name.text().strip()
        if not name:
            return
        custom_rows.append({"item_name": name, "name": name, "quantity": 1, "matched_price": 0, "custom": True})
        custom_toggle.setText(f"＋ 新增附件（已新增 {len(custom_rows)} 项）")
        custom_name.clear()
        custom_name.hide()
        custom_add.hide()
        custom_cancel.hide()
        custom_toggle.show()

    custom_toggle.clicked.connect(show_custom_input)
    custom_add.clicked.connect(add_custom)
    custom_cancel.clicked.connect(cancel_custom_input)
    custom_name.returnPressed.connect(add_custom)
    dialog.setObjectName("scheme2AttachmentOverlay")
    dialog.setModal(False)
    dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
    dialog.setMinimumSize(0, 0)
    top_left = anchor.mapTo(window, QPoint(0, 0))
    dialog.setGeometry(top_left.x(), top_left.y(), anchor.width(), anchor.height())

    def apply_selection():
        selected = dialog.collect_attachments()
        selected = list(selected or []) + custom_rows
        window.attachments = [dict(item) for item in selected if isinstance(item, dict)]
        _retain_manual_attachment_names(window)
        window.attachment_default_opt_outs = set(getattr(dialog, "default_selection_opt_outs", set()))
        window.attachment_default_quantity_overrides = set(getattr(dialog, "default_quantity_manual_overrides", set()))
        refresh = getattr(window, "update_attachment_view", None)
        if callable(refresh):
            refresh()
        window._scheme2_attachments_manual = True
        _set_dirty(window, True)
        _refresh_scheme2_attachment_summary(window)
        window._scheme2_attachment_overlay = None
        dialog.deleteLater()

    def close_overlay():
        window._scheme2_attachment_overlay = None
        dialog.deleteLater()

    dialog.accepted.connect(apply_selection)
    dialog.rejected.connect(close_overlay)
    window._scheme2_attachment_overlay = dialog
    dialog.show()
    dialog.setFixedSize(anchor.size())
    dialog.move(top_left)
    dialog.raise_()


def _open_attachment_overlay(window, _dialog_class, anchor):
    current = getattr(window, "_scheme2_attachment_overlay", None)
    if current is not None:
        try:
            current.raise_()
            current.show()
            return
        except RuntimeError:
            window._scheme2_attachment_overlay = None
    door_counts_getter = getattr(window, "door_counts", None)
    door_counts = door_counts_getter() if callable(door_counts_getter) else None
    dialog = _SchemeAttachmentDialog(
        [dict(item) for item in getattr(window, "attachments", []) if isinstance(item, dict)],
        _current_product_code(window),
        window,
        door_counts=door_counts,
    )
    top_left = anchor.mapTo(window, QPoint(0, 0))
    dialog.setGeometry(top_left.x(), top_left.y(), anchor.width(), anchor.height())

    def apply_selection():
        window.attachments = dialog.collect_attachments()
        _retain_manual_attachment_names(window)
        window.current_result = None
        window._attachment_v2_line_id = None
        window.attachment_default_opt_outs = set()
        window.attachment_default_quantity_overrides = set()
        refresh = getattr(window, "update_attachment_view", None)
        if callable(refresh):
            refresh()
        window._scheme2_attachments_manual = True
        _set_dirty(window, True)
        _refresh_scheme2_attachment_summary(window)
        window._scheme2_attachment_overlay = None
        dialog.deleteLater()

    def close_overlay():
        window._scheme2_attachment_overlay = None
        dialog.deleteLater()

    dialog.accepted.connect(apply_selection)
    dialog.rejected.connect(close_overlay)
    window._scheme2_attachment_overlay = dialog
    dialog.show()
    dialog.setFixedSize(anchor.size())
    dialog.move(top_left)
    dialog.raise_()
    dialog.reload_catalog()


def _retain_manual_attachment_names(window):
    if not attachment_names_manual_only(window):
        return
    from attachment_v2_client import preserve_copied_attachment_name
    window.attachments = [preserve_copied_attachment_name(row,row) for row in window.attachments]
    for row in window.attachments:
        row['copied_attachment_name'] = str(row.get('item_name') or row.get('name') or '').strip()


def _attachment_chip_text(item):
    name = str(item.get("item_name") or item.get("name") or "附件").strip()
    category = str(item.get("category_level1") or item.get("attachment_category") or "").strip()
    cabinet_number = _ganged_attachment_number(item)
    if cabinet_number is not None:
        return f"柜体{cabinet_number}：{category or '底座'}：{name}"
    if item.get("custom"):
        quantity = max(1, int(_number(item.get("quantity"), 1)))
        return f"临时：{name} ×{quantity}"
    if category and name and name != category:
        return f"{category}：{name}"
    return f"{category or name} ✓"


def _remove_scheme2_attachment(window, index):
    if getattr(window, "_quote_scheme_read_only", False):
        return
    attachments = getattr(window, "attachments", [])
    if not 0 <= index < len(attachments):
        return
    attachments.pop(index)
    window._scheme2_attachments_manual = True
    window.current_result = None
    refresh = getattr(window, "update_attachment_view", None)
    if callable(refresh):
        refresh()
    _refresh_scheme2_attachment_summary(window)
    _set_dirty(window, True)


def _refresh_scheme2_attachment_summary(window):
    summary = getattr(window, "scheme2_attachment_summary", None)
    if not isinstance(summary, QFrame) or summary.layout() is None:
        return
    layout = summary.layout()
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
    attachments = [item for item in getattr(window, "attachments", []) if isinstance(item, dict)]
    if not attachments:
        empty = QLabel("未选择附件")
        empty.setObjectName("scheme2AttachmentEmpty")
        layout.addWidget(empty)
    else:
        for index, attachment in enumerate(attachments):
            row = QFrame()
            row.setObjectName("scheme2AttachmentChipRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(4)
            chip = QLabel(_attachment_chip_text(attachment))
            chip.setObjectName("scheme2AttachmentChip")
            chip.setProperty("temporary", bool(attachment.get("custom")))
            chip.setWordWrap(True)
            chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            remove = QToolButton()
            remove.setObjectName("scheme2AttachmentRemove")
            remove.setText("×")
            remove.setToolTip("删除此附件")
            remove.setAccessibleName(f"删除附件：{_attachment_chip_text(attachment)}")
            remove.clicked.connect(lambda _checked=False, target=index: _remove_scheme2_attachment(window, target))
            row_layout.addWidget(chip)
            row_layout.addWidget(remove)
            layout.addWidget(row, 0, Qt.AlignmentFlag.AlignLeft)
    manual = bool(getattr(window, "_scheme2_attachments_manual", False))
    status = getattr(window, "scheme2_attachment_status", None)
    if isinstance(status, QLabel):
        status.setText("人工修改 ✎" if manual else "AI 已匹配 ✓")
        status.setProperty("manual", manual)
        status.style().unpolish(status)
        status.style().polish(status)
    card = getattr(window, "scheme2_attachment_card", None)
    if isinstance(card, QFrame):
        card.setProperty("provenanceState", "manual" if manual else "ai")
        card.style().unpolish(card)
        card.style().polish(card)
    button = getattr(window, "scheme2_attachment_button", None)
    if isinstance(button, QPushButton):
        button.setText("修改…" if attachments else "选择附件…")


def _clear_scheme2_attachments(window):
    """Clear the completed order's attachments from data, UI and page state."""

    window.attachments = []
    window._attachment_names_manual_only = False
    window._scheme2_attachments_manual = False
    refresh = getattr(window, "update_attachment_view", None)
    if callable(refresh):
        refresh()
    _refresh_scheme2_attachment_summary(window)
    pages = getattr(window, "_scheme2_drawing_pages", [])
    page_index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    if 0 <= page_index < len(pages) and isinstance(pages[page_index].get("state"), dict):
        pages[page_index]["state"]["attachments"] = []
        pages[page_index]["state"]["attachments_manual"] = False
        pages[page_index]['state']['attachment_names_manual_only'] = False


def _configure_option_page(window, namespace):
    old_page = window.stack.widget(OPTION_ROUTE)
    page = QWidget()
    page.setObjectName("scheme2OptionPage")
    page_layout = QVBoxLayout(page)
    page_layout.setContentsMargins(0, 0, 0, 0)
    page_layout.setSpacing(0)
    service = old_page.findChild(QLabel, "serviceStatusBadge")
    if service is None:
        service = QLabel("报价服务已连接")
    else:
        _detach(service)
    service.setObjectName("scheme2ServiceStatus")
    service.setWordWrap(True)
    service.setAlignment(Qt.AlignmentFlag.AlignCenter)
    nav_layout = window.scheme2_nav.layout()
    nav_layout.insertWidget(max(0, nav_layout.count() - 1), service)
    window.scheme2_service_status = service

    workspace = QSplitter(Qt.Orientation.Horizontal)
    workspace.setObjectName("scheme2Workspace")
    workspace.setHandleWidth(1)
    workspace.setChildrenCollapsible(False)
    page_layout.addWidget(workspace, 1)

    left_scroll = QScrollArea()
    left_scroll.setObjectName("scheme2OptionScroll")
    left_scroll.setWidgetResizable(True)
    left_scroll.setFrameShape(QFrame.Shape.NoFrame)
    left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    left = QWidget()
    left.setObjectName("scheme2OptionForm")
    form = QVBoxLayout(left)
    form.setContentsMargins(14, 4, 14, 16)
    form.setSpacing(11)
    form_title = QLabel("选型配置")
    form_title.setObjectName("scheme2SectionTitle")
    form.addWidget(form_title)
    window.scheme2_provenance_labels = {}
    window.scheme2_manual_fields = set()

    order_number = QLineEdit()
    order_number.setObjectName("scheme2OrderNumber")
    order_number.hide()
    order_number.textChanged.connect(lambda _text: _refresh_quote_page(window))
    window.scheme2_order_number = order_number

    name_edit = QLineEdit()
    name_edit.setObjectName("scheme2NameInput")
    name_edit.setPlaceholderText("名称（默认取图纸文件名，可修改）")
    name_edit.hide()
    window.scheme2_name_edit = name_edit
    product = _detach(getattr(window, "product_combo", None))
    if product is not None:
        product.setObjectName("scheme2ProductCombo")
        placeholder_index = next((
            index for index in range(product.count())
            if product.itemData(index) is None
            and (index == 0 or "产品型号" in product.itemText(index))
        ), -1)
        product.setProperty("schemePlaceholderIndex", placeholder_index)
        product_field = _option_field(window, "产品", product)
        _promote_option_label(product_field)
        _style_scheme_dropdown(product, product_field)
        _refresh_product_placeholder(product)
        product.currentIndexChanged.connect(lambda *_: _refresh_product_placeholder(product))
        form.addWidget(product_field)
    form.addWidget(_scheme2_group_title("尺寸（宽*深*高 mm）"))
    specification = _detach(getattr(window, "quote_spec_edit", None))
    if specification is not None:
        dimension_field = _option_field(window, "总尺寸", specification, "dimensions")
        form.addWidget(dimension_field)
        window.scheme2_dimension_field = dimension_field
        specification.textEdited.connect(lambda *_: _mark_manual(window, "dimensions"))
    ganged = _detach(getattr(window, "ganged_cabinet_panel", None))
    if ganged is not None:
        ganged.hide()
    ganged_dimensions = QFrame()
    ganged_dimensions.setObjectName("scheme2GangedDimensions")
    ganged_dimensions.setLayout(QVBoxLayout())
    ganged_dimensions.layout().setContentsMargins(0, 0, 0, 0)
    ganged_dimensions.layout().setSpacing(8)
    ganged_dimensions.hide()
    form.addWidget(ganged_dimensions)
    window.scheme2_ganged_dimensions = ganged_dimensions
    quantity = _detach(getattr(window, "quantity_spin", None))
    if quantity is not None:
        quantity_field = _option_field(window, "数量", quantity)
        _promote_option_label(quantity_field)
        form.addWidget(quantity_field)

    form.addWidget(_scheme2_group_title("材质 / 表面处理 / 颜色"))
    material = _detach(getattr(window, "material_combo", None))
    coating = _detach(getattr(window, "coating_combo", None))
    if material is not None:
        for index in range(material.count()):
            identity = f"{material.itemText(index)} {material.itemData(index) or ''}".upper()
            for code, label in (("SUS304", "不锈钢 SUS304"), ("SUS316", "不锈钢 SUS316"), ("SECC", "碳钢 SECC")):
                if code in identity:
                    material.setItemText(index, label)
                    break
        material_field = _option_field(window, "", material, "material")
        _style_scheme_dropdown(material, material_field)
        form.addWidget(material_field)
        material.activated.connect(lambda *_: _mark_manual(window, "material"))
    if coating is not None:
        current_coating = coating.currentData()
        coating_items = {
            coating.itemText(index).strip(): coating.itemData(index)
            for index in range(coating.count())
            if coating.itemText(index).strip() != "皱纹" and str(coating.itemData(index) or "").strip() != "皱纹"
        }
        with QSignalBlocker(coating):
            coating.clear()
            for text in ("无", "平光", "橘纹"):
                if text in coating_items:
                    coating.addItem(text, coating_items[text])
            for text, data in coating_items.items():
                if text not in {"无", "平光", "橘纹"}:
                    coating.addItem(text, data)
            restored = coating.findData(current_coating)
            coating.setCurrentIndex(restored if restored >= 0 else 0)
        coating_field = _option_field(window, "", coating, "coating")
        _style_scheme_dropdown(coating, coating_field)
        form.addWidget(coating_field)
        coating.activated.connect(lambda *_: _mark_manual(window, "coating"))
    color = QComboBox()
    color.setObjectName("scheme2ColorCombo")
    color.addItems(("RAL7035 浅灰", "RAL7032 灰", "RAL9005 黑", "RAL9016 白", "RAL5015 蓝", "自定义…"))
    color.setEditable(True)
    color.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    color.lineEdit().setPlaceholderText("输入颜色名称或色号…")
    color.lineEdit().setClearButtonEnabled(True)

    def color_selected(index):
        custom = index == color.findText("自定义…")
        editor = color.lineEdit()
        if custom:
            with QSignalBlocker(color):
                color.setEditText("")
            editor.setPlaceholderText("请输入自定义颜色")
            editor.setFocus()
        else:
            editor.setPlaceholderText("输入颜色名称或色号…")
        editor.setObjectName("scheme2ColorManualInput" if custom else "")
        editor.setAccessibleName("自定义颜色" if custom else "颜色")
        editor.setClearButtonEnabled(True)
        color.setProperty("manualEntry", custom)
        color.style().unpolish(color)
        color.style().polish(color)
        _mark_manual(window, "color")

    preset_colors = {color.itemText(index) for index in range(color.count() - 1)}

    def color_typed(text):
        manual = bool(text.strip()) and text not in preset_colors
        color.setProperty("manualEntry", manual)
        editor = color.lineEdit()
        editor.setObjectName("scheme2ColorManualInput" if manual else "")
        editor.setAccessibleName("自定义颜色" if manual else "颜色")
        if manual:
            _mark_manual(window, "color")
        color.style().unpolish(color)
        color.style().polish(color)
        _set_dirty(window, True)

    color.activated.connect(color_selected)
    color.editTextChanged.connect(color_typed)
    window.scheme2_color_combo = color
    color_field = _option_field(window, "", color, "color")
    _style_scheme_dropdown(color, color_field, color.count() - 1)
    form.addWidget(color_field)
    thickness = _detach(getattr(window, "cabinet_body_thickness_spin", None))
    if thickness is not None:
        thickness_field = _option_field(window, "箱体料厚", thickness)
        _promote_option_label(thickness_field)
        if isinstance(thickness, QComboBox):
            _style_scheme_dropdown(thickness, thickness_field)
        coefficient = _sidebar_price_spin(10, 2)
        coefficient.setAccessibleName("料厚补价系数")
        coefficient.setToolTip("仅 JS、JA、JE、JP、JM 的非标料厚使用：含废料成本计价重量差 × 本系数，补价不打折。默认10元/kg。")
        coefficient.setParent(window)
        coefficient.hide()
        window.thickness_surcharge_coefficient_spin = coefficient
        form.addWidget(thickness_field)
        window._sync_thickness_coefficient_state = lambda: coefficient.setEnabled(
            float(thickness.value()) > 1.5 and not getattr(window, '_quote_scheme_read_only', False))
        def thickness_changed(_value):
            with QSignalBlocker(coefficient): coefficient.setValue(10)
            window._sync_thickness_coefficient_state()
        thickness.valueChanged.connect(thickness_changed)
        thickness_changed(thickness.value())
        coefficient.valueChanged.connect(lambda *_: window.refresh_discounted_totals() if getattr(window, 'current_result', None) else None)
        coefficient.editingFinished.connect(lambda: _set_dirty(window, True))

    form.addWidget(_scheme2_group_title("门型"))
    door_host = QFrame()
    door_host.setObjectName("scheme2RegularDoors")
    doors = QGridLayout()
    door_host.setLayout(doors)
    doors.setContentsMargins(0, 0, 0, 0)
    doors.setHorizontalSpacing(8)
    single = _detach(getattr(window, "single_door_combo", None))
    double = _detach(getattr(window, "double_door_combo", None))
    # The recovered core retains its numeric selectors as nonvisual adapters.
    for legacy in (single, double):
        if legacy is not None:
            legacy.setParent(window); legacy.hide()
    front, rear = _new_door_position_controls(door_host)
    window.front_door_combo, window.rear_door_combo = front, rear
    window._sync_door_position_controls = lambda: _sync_door_position_controls(window)
    window._door_position_enabled_filter = _DoorPositionEnabledFilter(window)
    for legacy in (single, double):
        if legacy is not None: legacy.installEventFilter(window._door_position_enabled_filter)
    _sync_door_position_controls(window)
    for column, caption, control in ((0, '前门', front), (1, '后门', rear)):
        field = _option_field(window, caption, control)
        _style_scheme_dropdown(control, field)
        doors.addWidget(field, 0, column)
        control.currentIndexChanged.connect(lambda _index: _door_position_changed(window, front, rear))
    form.addWidget(door_host)
    window.scheme2_regular_doors = door_host
    ganged_doors = QFrame()
    ganged_doors.setObjectName("scheme2GangedDoors")
    ganged_doors.setLayout(QVBoxLayout())
    ganged_doors.layout().setContentsMargins(0, 0, 0, 0)
    ganged_doors.layout().setSpacing(8)
    ganged_doors.hide()
    form.addWidget(ganged_doors)
    window.scheme2_ganged_doors = ganged_doors

    attachment_card = QFrame()
    attachment_card.setObjectName("scheme2AttachmentCard")
    attachment_layout = QVBoxLayout(attachment_card)
    attachment_layout.setContentsMargins(10, 9, 10, 10)
    attachment_layout.setSpacing(6)
    attachment_header = QHBoxLayout()
    attachment_title = QLabel("附件")
    attachment_title.setObjectName("scheme2OptionGroupTitle")
    attachment_header.addWidget(attachment_title)
    attachment_header.addStretch(1)
    attachment_status = QLabel()
    attachment_status.setObjectName("scheme2AttachmentStatus")
    attachment_header.addWidget(attachment_status)
    attachment_button = old_page.findChild(QPushButton, "quietAction")
    if attachment_button is not None:
        _detach(attachment_button)
        attachment_button.setObjectName("scheme2AttachmentModify")
        try:
            attachment_button.clicked.disconnect()
        except RuntimeError:
            pass
        attachment_button.clicked.connect(
            lambda _checked=False: _open_attachment_overlay(
                window, namespace["AttachmentDialog"], left_scroll
            )
        )
        attachment_header.addWidget(attachment_button)
    attachment_layout.addLayout(attachment_header)
    attachment_table = _detach(getattr(window, "attachment_summary_table", None))
    if isinstance(attachment_table, QTableWidget):
        attachment_table.hide()
    attachment_summary = QFrame()
    attachment_summary.setObjectName("scheme2AttachmentSummary")
    attachment_summary.setLayout(QVBoxLayout())
    attachment_summary.layout().setContentsMargins(0, 0, 0, 0)
    attachment_summary.layout().setSpacing(5)
    attachment_layout.addWidget(attachment_summary)
    window.scheme2_attachment_card = attachment_card
    window.scheme2_attachment_status = attachment_status
    window.scheme2_attachment_button = attachment_button
    window.scheme2_attachment_summary = attachment_summary
    _refresh_scheme2_attachment_summary(window)
    form.addWidget(attachment_card)
    form.addStretch(1)
    left_scroll.setWidget(left)
    workspace.addWidget(left_scroll)

    quote_date = getattr(window, "quote_date", None)
    if quote_date is not None:
        quote_date.setDate(QDate.currentDate())
        quote_date.hide()
    for name in ("waste_factor_spin", "labor_multiplier", "freight_spin", "formula_discount"):
        control = getattr(window, name, None)
        if control is not None:
            if name == "formula_discount" and hasattr(control, "setValue"):
                control.setValue(1.0)
            control.hide()

    right = getattr(window, "quote_drawing_preview", None)
    right_shell = QFrame()
    right_shell.setObjectName("scheme2DrawingShell")
    right_layout = QVBoxLayout(right_shell)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(0)
    counter = QLabel("已识别 0 / 0")
    counter.setObjectName("scheme2CompletionPill")
    page_selector = QSpinBox()
    page_selector.setObjectName("scheme2PageSelector")
    page_selector.setPrefix("第 ")
    page_selector.setSuffix(" 页")
    page_selector.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
    page_selector.setFixedWidth(82)
    page_selector.setEnabled(False)
    quoted_badge = QLabel("已报价")
    quoted_badge.setObjectName("scheme2QuotedBadge")
    quoted_badge.hide()
    if right is not None:
        _detach(right)
        for label in right.findChildren(QLabel):
            if label.objectName() in {"cardTitle", "cardSubtitle"}:
                label.hide()
        for tool in right.findChildren(QPushButton):
            if tool.text().strip() in {"返回图纸识别", "返回报价计算"}:
                tool.hide()
        canvas = getattr(right, "canvas", None)
        if canvas is not None:
            canvas.setObjectName("scheme2DrawingCanvas")
        right.navigation_layout.insertWidget(3, counter)
        right.navigation_layout.insertWidget(4, page_selector)
        right.navigation_layout.addWidget(quoted_badge)
        right.message.hide()
        right_layout.addWidget(right, 1)
        right.show()
        footer = QFrame()
        footer.setObjectName("scheme2RecognitionFooter")
        footer.setFixedHeight(DRAWING_FOOTER_HEIGHT)
        footer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(footer)
        row.setContentsMargins(10, 8, 10, 8)
        status = QLabel("等待图纸识别")
        status.setObjectName("scheme2RecognitionStatus")
        progress = _ClickableProgressBar()
        progress.setObjectName("scheme2AddProgress")
        progress.setRange(0, 5)
        progress.setTextVisible(True)
        progress.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        progress.hide()
        more = QToolButton()
        more.setObjectName("scheme2MoreMenu")
        more.setText("更多")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        more.setMenu(menu)
        tools_by_text = {tool.text().strip(): tool for tool in right.findChildren(QPushButton)}
        for tool_name in ("手写笔", "文字框", "框选", "撤销", "删除选中", "清除"):
            tool = tools_by_text.get(tool_name)
            if tool is not None:
                action = menu.addAction(tool_name)
                action.triggered.connect(tool.click)
                tool.hide()
        menu.addSeparator()
        replace_action = menu.addAction("替换当前图纸")
        replace_action.triggered.connect(lambda: _replace_current_scheme2_drawing(window))
        for control_type in (QComboBox, QSpinBox):
            for control in right.findChildren(control_type):
                control.hide()
        manage = QPushButton("导入图纸")
        manage.setObjectName("scheme2PrimaryGhost")
        add = QPushButton("加入报价清单")
        add.setObjectName("scheme2PrimaryAction")
        row.addWidget(status, 1)
        row.addWidget(progress)
        row.addWidget(more)
        row.addWidget(manage)
        row.addWidget(add)
        right.layout().addWidget(footer)
        manage.clicked.connect(lambda: _import_scheme2_drawings(window))
        add.clicked.connect(lambda: _calculate_and_add(window))
        progress.clicked.connect(lambda: _show_add_failure_reason(window))
        try:
            right.previous.clicked.disconnect()
        except RuntimeError:
            pass
        try:
            right.next.clicked.disconnect()
        except RuntimeError:
            pass
        right.previous.clicked.connect(lambda: _change_scheme2_page(window, -1))
        right.next.clicked.connect(lambda: _change_scheme2_page(window, 1))
        page_selector.valueChanged.connect(
            lambda value: _activate_scheme2_page(window, value - 1)
            if value > 0 and value - 1 != getattr(window, "_scheme2_drawing_page_index", -1)
            else None
        )
        original_update_tools = right.update_tools

        def update_page_tools(preview):
            original_update_tools()
            _sync_scheme2_page_navigation(window)

        right.update_tools = MethodType(update_page_tools, right)
        window._scheme2_import_button = manage
        window.scheme2_recognition_status = status
        window.scheme2_completion = counter
        window.scheme2_page_selector = page_selector
        window.scheme2_quoted_badge = quoted_badge
        window.scheme2_add_button = add
        window.scheme2_add_progress = progress
        _sync_scheme2_page_navigation(window)
    workspace.addWidget(right_shell)
    workspace.setStretchFactor(0, 0)
    workspace.setStretchFactor(1, 1)
    window.scheme2_option_splitter = workspace
    window.scheme2_option_form_widget = left_scroll
    window.scheme2_drawing_widget = right_shell

    if specification is not None:
        specification.textChanged.connect(
            lambda *_: QTimer.singleShot(0, lambda: _refresh_scheme2_ganged_ui(window))
        )
    if product is not None:
        product.activated.connect(
            lambda *_: QTimer.singleShot(0, lambda: _refresh_scheme2_ganged_ui(window))
        )
    QTimer.singleShot(0, lambda: _refresh_scheme2_ganged_ui(window))

    for control in (
        name_edit, window.quote_spec_edit, window.product_combo, window.quantity_spin,
        window.material_combo, window.coating_combo, color, thickness,
        window.single_door_combo, window.double_door_combo, window.front_door_combo, window.rear_door_combo,
    ):
        if control is None:
            continue
        keep_drawing = lambda *_: QTimer.singleShot(
            0, lambda: _restore_scheme2_drawing_on_option_page(window)
        )
        if isinstance(control, QLineEdit):
            control.textEdited.connect(lambda *_: _set_dirty(window, True))
            control.textEdited.connect(keep_drawing)
        elif isinstance(control, QComboBox):
            control.activated.connect(lambda *_: _set_dirty(window, True))
            control.activated.connect(keep_drawing)
        elif isinstance(control, QAbstractSpinBox):
            control.editingFinished.connect(lambda: _set_dirty(window, True))
            control.editingFinished.connect(keep_drawing)

    for name in ("primaryQuoteAction", "secondaryQuoteAction", "quietQuoteAction"):
        button = window.findChild(QPushButton, name)
        if button is not None and button is not attachment_button:
            button.hide()
    _retire_quote_action_dock(window)
    window.stack.removeWidget(old_page)
    old_page.setParent(window)
    old_page.hide()
    window.scheme2_legacy_quote_page = old_page
    window.stack.insertWidget(OPTION_ROUTE, page)
    if hasattr(window, "quote_right_stack"):
        window.quote_right_stack.setCurrentIndex(0)


def _monitor_formula_calculation(window):
    """Restore the scheme action when formula preparation ends without a quote."""

    previous = getattr(window, "_scheme2_formula_monitor", None)
    if isinstance(previous, QTimer):
        previous.stop()
        previous.deleteLater()
    timer = QTimer(window)
    timer.setInterval(200)
    window._scheme2_formula_monitor = timer

    def running(worker):
        try:
            return worker is not None and worker.isRunning()
        except RuntimeError:
            return False

    def check():
        if not getattr(window, "_scheme2_add_after_calculate", False):
            timer.stop()
            return
        if getattr(window, "quote_calculation_in_progress", False) or running(getattr(window, "worker", None)):
            return
        debounce = getattr(window, "_formula_template_debounce_timer", None)
        if (
            getattr(window, "_pending_formula_calculation", False)
            or running(getattr(window, "template_worker", None))
            or running(getattr(window, "ganged_template_worker", None))
            or (isinstance(debounce, QTimer) and debounce.isActive())
        ):
            return
        timer.stop()
        risk = getattr(window, "risk_label", None)
        detail = risk.text().strip() if isinstance(risk, QLabel) else ""
        window.show_error(detail or "公式模板未能完成计算，请重试。")

    timer.timeout.connect(check)
    timer.start()


def _retire_paused_quote_worker(window, worker):
    getattr(window, "_scheme2_paused_quote_workers", set()).discard(worker)
    worker.deleteLater()
    if getattr(window, "_scheme2_close_after_quote_pause", False) and not getattr(window, "_scheme2_paused_quote_workers", set()):
        QTimer.singleShot(0, window.close)


def _retire_workspace_workers(window, names):
    """Detach obsolete callbacks, retaining Qt threads until they finish safely."""
    retired = getattr(window, "_scheme2_paused_quote_workers", set())
    window._scheme2_paused_quote_workers = retired
    for name in names:
        worker = getattr(window, name, None)
        setattr(window, name, None)
        if worker is None or worker in retired:
            continue
        try:
            running = worker.isRunning()
        except RuntimeError:  # A completed worker may already be deleteLater'd.
            continue
        worker._client_cancelled = True
        worker.requestInterruption()
        for signal_name in ("succeeded", "failed", "progress", "retrying", "finished"):
            signal = getattr(worker, signal_name, None)
            if signal is not None:
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
        retired.add(worker)
        worker.finished.connect(lambda stopped=worker: _retire_paused_quote_worker(window, stopped))
        if not running:
            _retire_paused_quote_worker(window, worker)


def _invalidate_quote_calculation(window):
    """Cancel this client flow without terminating a live Qt/network thread."""
    window._scheme2_calculation_epoch = getattr(window, "_scheme2_calculation_epoch", 0) + 1
    window._scheme2_calculation_paused = True
    window._scheme2_add_paused_at = time.monotonic()
    window._scheme2_add_after_calculate = False
    window._pending_formula_calculation = False
    window.quote_calculation_in_progress = False
    window.template_serial = getattr(window, "template_serial", 0) + 1
    window.current_result = None
    window.pending_quote_signature = None
    retire_quote_request(window)
    for name in ("_scheme2_formula_monitor", "_scheme2_add_elapsed_timer", "_quote_progress_timer", "_formula_template_debounce_timer"):
        timer = getattr(window, name, None)
        if isinstance(timer, QTimer):
            timer.stop()
    _retire_workspace_workers(window, (
        "worker", "template_worker", "ganged_template_worker", "_scheme2_attachment_catalog_worker"))


def _pause_quote_calculation(window):
    _invalidate_quote_calculation(window)
    window.scheme2_add_button.setEnabled(True)
    window.scheme2_add_button.setText("重试")
    window.scheme2_add_button.setToolTip("手动重新发起计算；不会自动重试")
    progress = window.scheme2_add_progress
    _set_add_progress(window, int(progress.property("step") or 3), "已暂停，点击重试重新计算")
    progress.setProperty("paused", True)
    _refresh_add_progress_display(window)
    window.risk_label.setText("计算已暂停；旧任务结果不会采用，点击“重试”可重新计算。")
    LOGGER.info("quote calculation paused by operator epoch=%s request_id=%s", window._scheme2_calculation_epoch,
                getattr(window, "_quote_progress_request_id", ""))


def _reset_scheme2_workspace(window):
    """A fresh scheme is not the per-cabinet reset, which retains selections."""
    window._quote_order_nature = 'UNCLASSIFIED'
    window._quote_order_nature_locked = False
    window._scheme2_workspace_epoch = getattr(window, "_scheme2_workspace_epoch", 0) + 1
    loading = getattr(window, "_scheme2_loading_order", False)
    window._scheme2_loading_order = True
    try:
        _invalidate_quote_calculation(window)
        overlay = getattr(window, "_scheme2_attachment_overlay", None)
        if overlay is not None:
            overlay.reject()
            window._scheme2_attachment_overlay = None
        controller = window._scheme2_document_controller
        controller.reset()
        # A document precheck has no writes. Export/confirmation is allowed to
        # finish before starting a new scheme (guarded by the scheme centre).
        preview_worker = getattr(controller, "preview_worker", None)
        if preview_worker is not None:
            window._scheme2_retired_preview_worker = preview_worker
            controller.preview_worker = None
        _retire_workspace_workers(window, (
            "_scheme2_page_worker", "_scheme2_order_load_worker", "_scheme2_order_save_worker",
            "_scheme2_retired_preview_worker", "history_worker"))
        # Prevent change handlers from scheduling new templates, marking fields
        # as manual, or saving an intermediate, half-cleared workspace.
        with ExitStack() as blockers:
            signal_blockers = []
            for name in (
                "model_edit", "scheme2_name_edit", "quote_spec_edit", "product_combo",
                "material_combo", "coating_combo", "scheme2_color_combo", "company_combo", "scheme2_company",
                "quantity_spin", "cabinet_body_thickness_spin", "thickness_surcharge_coefficient_spin", "width_spin", "height_spin", "depth_spin",
                "single_door_combo", "double_door_combo", "freight_spin", "waste_factor_spin",
                "labor_multiplier", "formula_discount", "quick_discount", "notes_text", "scheme2_order_number",
            ):
                control = getattr(window, name, None)
                if control is not None:
                    signal_blockers.append(blockers.enter_context(QSignalBlocker(control)))
            window.reset_current_cabinet()
            # The recovered per-cabinet reset explicitly unblocks some inputs.
            # Reapply our outer guard before clearing the whole scheme.
            for blocker in signal_blockers:
                blocker.reblock()
            window.quantity_spin.setValue(1)
            for name, value in (("single_door_combo", 1), ("double_door_combo", 0)):
                combo = getattr(window, name)
                combo.setCurrentIndex(combo.findData(value))
            window.scheme2_name_edit.clear()
            window.quote_spec_edit.clear()
            for name in ("product_combo", "material_combo", "coating_combo", "scheme2_color_combo",
                         "company_combo", "scheme2_company"):
                combo = getattr(window, name, None)
                if isinstance(combo, QComboBox):
                    combo.setCurrentIndex(-1)
                    if combo.isEditable():
                        combo.clearEditText()
            window.scheme2_order_number.clear()
            window.scheme2_order_number.setToolTip("")
        # Per-cabinet defaults can restart history/template debounce timers.
        for name in ("_scheme2_recognition_elapsed_timer", "_scheme2_order_save_timer", "scheme2_undo_timer",
                     "_history_price_timer", "_formula_template_debounce_timer"):
            timer = getattr(window, name, None)
            if isinstance(timer, QTimer):
                timer.stop()
        window._persistent_product_selection = None
        window.draft_items = []
        window.recognized_drawings, window.recognized_documents = [], []
        window._draft_drawing_refs = {}
        window.active_drawing = window._quote_drawing = None
        window._scheme2_drawing_pages, window._scheme2_drawing_page_index = [], -1
        window._scheme2_recognition_key = window._scheme2_recognition_started_at = None
        window._scheme2_edit_item = window._scheme2_detail_item = window._scheme2_deleted = None
        window._scheme2_new_quote_required = False
        window._scheme2_clear_attachments_on_return = False
        window._attachment_names_manual_only = False
        window._scheme2_active_settings = None
        window._scheme2_advancing = False
        window.current_template_code = None
        window._attachment_v2_line_id = None
        window._v2_confirmation_inputs = []
        window._quote_progress_state, window._quote_progress_request_id = {}, ""
        window.pending_export_path = None
        window._scheme2_export_validation_passed = False
        window.scheme2_manual_fields.clear()
        for badge in window.scheme2_provenance_labels.values():
            badge.setText("待识别")
            badge.setObjectName("scheme2ProvenancePending")
            shell = badge.parentWidget()
            shell.setProperty("provenanceState", "pending")
            for widget in (shell, badge):
                widget.style().unpolish(widget)
                widget.style().polish(widget)
        _clear_scheme2_attachments(window)
        window.scheme2_attachment_status.setText("未选择附件")
        window.scheme2_attachment_card.setProperty("provenanceState", "pending")
        window.scheme2_attachment_card.style().unpolish(window.scheme2_attachment_card)
        window.scheme2_attachment_card.style().polish(window.scheme2_attachment_card)
        preview = getattr(window, "quote_drawing_preview", None)
        if preview is not None:
            preview.reset_workspace()
        progress = window.scheme2_add_progress
        window._scheme2_add_started_at = window._scheme2_add_phase_started_at = None
        window._scheme2_add_paused_at = window._scheme2_add_phase_key = None
        for key, value in (("step", 0), ("stepLabel", ""), ("failed", False),
                           ("paused", False), ("failureReason", "")):
            progress.setProperty(key, value)
        progress.reset()
        progress.setFormat("")
        progress.setToolTip("")
        progress.setAccessibleName("")
        progress.setCursor(Qt.CursorShape.ArrowCursor)
        progress.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        progress.hide()
        progress.style().unpolish(progress)
        progress.style().polish(progress)
        window.scheme2_add_button.setText("加入报价清单")
        window.scheme2_add_button.setToolTip("")
        window.scheme2_add_button.setEnabled(True)
        window.scheme2_cost_undo.hide()
        window.scheme2_detail_table.setRowCount(0)
        window.scheme2_detail_meta.clear()
        window.scheme2_detail_meta.setToolTip("")
        window.scheme2_detail_export.setEnabled(False)
        window.scheme2_save_button.setToolTip("保存当前页面、图纸、报价、成本明细及报价单")
        window.statusBar().clearMessage()
        _sync_scheme2_page_navigation(window)
        _refresh_scheme2_ganged_ui(window)
        _set_dirty(window, False)
        window.refresh_summary()
        controller.sync_buttons()
    finally:
        window._scheme2_loading_order = loading


def _calculate_and_add(window):
    if getattr(window, "_scheme2_add_after_calculate", False) or getattr(window, "quote_calculation_in_progress", False):
        _pause_quote_calculation(window)
        return
    if not _prepare_recognized_dimensions(window):
        return
    window._scheme2_calculation_epoch = getattr(window, "_scheme2_calculation_epoch", 0) + 1
    epoch = window._scheme2_calculation_epoch
    window._scheme2_calculation_paused = False
    window._scheme2_add_paused_at = None
    window._scheme2_add_started_at = time.monotonic()
    window._scheme2_add_phase_key = None
    window._quote_progress_request_id = ""
    elapsed_timer = getattr(window, "_scheme2_add_elapsed_timer", None)
    if isinstance(elapsed_timer, QTimer):
        elapsed_timer.start()
    pending_attachments = [
        item for item in getattr(window, "attachments", [])
        if isinstance(item, dict) and not item.get("custom") and (
            item.get("attachment_price_id") is None or item.get("quote_catalog_refresh_required"))
    ]
    from attachment_v2_client import (
        needs_base_height_resolution,
        needs_computer_tray_resolution,
        needs_ganged_door_resolution,
        needs_ganged_sized_attachment_resolution,
        needs_installation_board_resolution,
        needs_size_match_resolution,
    )
    pending_size_matches = (
        needs_ganged_door_resolution(window) or needs_ganged_sized_attachment_resolution(window)
        or needs_installation_board_resolution(window) or needs_computer_tray_resolution(window)
        or needs_base_height_resolution(window) or needs_size_match_resolution(window)
    )
    current = getattr(window, "current_result", None)
    valid = (
        not getattr(window, "_scheme2_new_quote_required", False)
        and not pending_attachments and not pending_size_matches
        and isinstance(current, dict)
        and current.get("input_signature") == window.quote_input_signature()
    )
    if valid:
        _set_add_progress(window, 5, "保存快照并生成行")
        _finish_add(window)
        return
    window._scheme2_add_after_calculate = True
    window.scheme2_add_button.setEnabled(True)
    window.scheme2_add_button.setText("暂停")
    window.scheme2_add_button.setToolTip("暂停当前计算，停止自动继续；之后可人工重试")
    _set_add_progress(window, 1, "校验输入")

    def calculate_quote():
        if epoch != getattr(window, "_scheme2_calculation_epoch", 0):
            return
        _set_add_progress(window, 3, "准备公式与报价请求")
        window.calculate()
        _monitor_formula_calculation(window)

    if pending_attachments or pending_size_matches:
        resolver = getattr(window, "resolve_attachments_for_quote", None)
        if not callable(resolver):
            window.show_error("附件价格库解析功能不可用")
            return
        _set_add_progress(window, 2, "读取附件价格库并匹配")
        resolver(calculate_quote, lambda message: window.show_error(message)
                 if epoch == getattr(window, "_scheme2_calculation_epoch", 0) else None)
        return
    _set_add_progress(window, 2, "附件价格已就绪")
    calculate_quote()


def _stamp_quote_result_signature(window):
    """Mark a completed quote reusable until a pricing input changes."""

    result = getattr(window, "current_result", None)
    signature_builder = getattr(window, "quote_input_signature", None)
    if isinstance(result, dict) and callable(signature_builder):
        result["input_signature"] = signature_builder()


def _refresh_add_progress_display(window):
    progress = getattr(window, "scheme2_add_progress", None)
    if progress is None:
        return
    step = int(progress.property("step") or 0)
    label = str(progress.property("stepLabel") or "")
    if not step and not label:
        # Resize/page changes must not reconstruct elapsed text for an idle flow.
        return
    started = getattr(window, "_scheme2_add_started_at", None)
    clock_end = getattr(window, "_scheme2_add_paused_at", None) or time.monotonic()
    elapsed = max(0.0, clock_end - started) if started is not None else 0.0
    phase_started = getattr(window, "_scheme2_add_phase_started_at", started)
    phase_elapsed = max(0.0, clock_end - phase_started) if phase_started is not None else 0.0
    footer = progress.parentWidget()
    progress.ensurePolished()
    metrics = QFontMetrics(progress.font())
    available = ADD_PROGRESS_MAX_WIDTH
    layout = footer.layout() if footer is not None else None
    if layout is not None:
        margins = layout.contentsMargins()
        peers = [layout.itemAt(index).widget() for index in range(layout.count())]
        peers = [peer for peer in peers if peer is not None and peer is not progress and not peer.isHidden()]
        available = max(ADD_PROGRESS_MIN_WIDTH, footer.width() - margins.left() - margins.right()
            - sum(peer.minimumSizeHint().width() for peer in peers) - layout.spacing() * len(peers))
    compact = footer is not None and footer.width() < ADD_PROGRESS_COMPACT_THRESHOLD
    short_label = label.replace("子柜已完成", "子柜").replace("模板已完成", "模板")
    short_label = short_label.replace("计算附件价格与成本", "计算附件").replace("保存报价快照", "保存快照")
    display = (f"{step}/5 {short_label} · {phase_elapsed:.1f}秒" if compact else
               f"{step}/5 {label} · {phase_elapsed:.1f}秒（累计{elapsed:.1f}秒）")
    if metrics.horizontalAdvance(display) + ADD_PROGRESS_TEXT_PADDING > available:
        display = f"{step}/5 {short_label} · {phase_elapsed:.1f}秒"
    if progress.property("failed"):
        display = f"{step}/5 失败 · {elapsed:.1f}秒"
    elif progress.property("paused"):
        display = f"{step}/5 已暂停 · {elapsed:.1f}秒"
    text_width = metrics.horizontalAdvance(display)
    width = min(available, ADD_PROGRESS_MAX_WIDTH, max(ADD_PROGRESS_MIN_WIDTH, text_width + ADD_PROGRESS_TEXT_PADDING))
    progress.setFixedWidth(width)
    progress.setFormat(metrics.elidedText(display, Qt.TextElideMode.ElideRight, width - ADD_PROGRESS_TEXT_PADDING))
    if layout is not None:
        layout.invalidate()
        layout.activate()
    progress.setAccessibleName(f"{step}/5 {label}")
    if not progress.property("failed"):
        request_id = getattr(window, "_quote_progress_request_id", "")
        progress.setToolTip(f"{label}\n本阶段：{phase_elapsed:.1f}秒\n累计：{elapsed:.1f}秒"
                            + (f"\n请求编号：{request_id}" if request_id else ""))


def _set_add_progress(window, step, label, failed=False, phase_key=None):
    progress = getattr(window, "scheme2_add_progress", None)
    if progress is None:
        return
    phase = phase_key or (int(step), str(label))
    previous = getattr(window, "_scheme2_add_phase_key", None)
    if previous != phase:
        previous_started = getattr(window, "_scheme2_add_phase_started_at", None)
        if previous_started is not None:
            LOGGER.info("quote UI phase finished phase=%s elapsed=%.3fs request_id=%s", previous,
                time.monotonic() - previous_started, getattr(window, "_quote_progress_request_id", ""))
        window._scheme2_add_phase_key = phase
        window._scheme2_add_phase_started_at = time.monotonic()
        LOGGER.info("quote UI phase started phase=%s step=%s request_id=%s", phase, step,
            getattr(window, "_quote_progress_request_id", ""))
    progress.show()
    progress.setValue(step)
    progress.setProperty("step", int(step))
    progress.setProperty("stepLabel", str(label))
    progress.setProperty("failed", failed)
    progress.setProperty("paused", False)
    _refresh_add_progress_display(window)
    progress.setProperty("failureReason", str(label).removeprefix("失败：").strip() if failed else "")
    if failed:
        progress.setToolTip("点击查看完整失败原因")
    progress.setCursor(Qt.CursorShape.PointingHandCursor if failed else Qt.CursorShape.ArrowCursor)
    progress.setFocusPolicy(Qt.FocusPolicy.StrongFocus if failed else Qt.FocusPolicy.NoFocus)
    progress.style().unpolish(progress)
    progress.style().polish(progress)
    if failed:
        timer = getattr(window, "_scheme2_add_elapsed_timer", None)
        if isinstance(timer, QTimer):
            timer.stop()


def _show_add_failure_reason(window):
    progress = getattr(window, "scheme2_add_progress", None)
    reason = str(progress.property("failureReason") or "").strip() if progress is not None else ""
    if reason:
        QMessageBox.warning(window, "失败原因", reason)


def _finish_discard_close(window):
    """End this close attempt without pretending the draft has been saved."""
    window._scheme2_discard_close_approved = False
    timer = getattr(window, "_scheme2_discard_close_timer", None)
    if timer is not None:
        timer.stop()
    controls = getattr(window, "_scheme2_discard_close_controls", None)
    if controls is not None:
        widget, enabled = controls
        widget.setEnabled(enabled)
        window._scheme2_discard_close_controls = None


def _discard_close_has_workers(window):
    preview = getattr(window, "quote_drawing_preview", None)
    if (getattr(preview, "_workers", [])
            or getattr(window, "_scheme2_match_workers", [])
            or getattr(window, "_scheme2_paused_quote_workers", set())):
        return True
    worker = getattr(window, "_scheme2_page_worker", None)
    if worker is not None and worker.isRunning():
        return True
    active = getattr(window, "active_background_threads", None)
    return bool(active and active())


def _defer_discard_close(window):
    """Retry the full close chain after workers stop; never terminate a thread."""
    if not getattr(window, "_scheme2_discard_close_approved", False):
        return
    # Own the retry while consent is latched, avoiding duplicate core/preview
    # callbacks. A later guard may still cancel and restore normal editing.
    window.close_after_workers = False
    window.close_after_pdf_cancel = False
    window._scheme2_match_close_requested = False
    window._scheme2_close_after_quote_pause = False
    if getattr(window, "_scheme2_discard_close_controls", None) is None:
        controls = window.centralWidget()
        if controls is not None:
            window._scheme2_discard_close_controls = (controls, controls.isEnabled())
            controls.setEnabled(False)
    timer = getattr(window, "_scheme2_discard_close_timer", None)
    if timer is None:
        timer = QTimer(window)
        timer.setSingleShot(True)
        window._scheme2_discard_close_timer = timer

        def retry():
            if not window.isVisible() or not window._scheme2_discard_close_approved:
                _finish_discard_close(window)
                return
            if _discard_close_has_workers(window):
                timer.start(100)
                return
            window.close()
            # A guard outside scheme2_ui rejected closing. Do not repeatedly
            # reopen its warning or keep consent for a future user close.
            if not timer.isActive():
                _finish_discard_close(window)

        timer.timeout.connect(retry)
    timer.start(100)
    window.statusBar().showMessage("正在安全结束后台任务，完成后自动关闭…")


def _set_dirty(window, dirty=True):
    window._scheme2_dirty = bool(dirty)
    if dirty:
        _restore_add_action(window)
    label = getattr(window, "scheme2_saved_status", None)
    if label is not None:
        label.setText("有未保存变更" if dirty else "快照已保存")
        label.setProperty("dirty", bool(dirty))
        label.style().unpolish(label)
        label.style().polish(label)


def _restore_add_action(window):
    add_button = getattr(window, "scheme2_add_button", None)
    if isinstance(add_button, QPushButton) and add_button.text() == "已加入":
        add_button.setText("加入报价清单")
        add_button.setEnabled(True)


def _previous_scheme2_quote_remark(item, *, legacy=False, include_quantities=True):
    """Build the formal quote remark only from confirmed program fields."""

    product = str(
        item.get("scheme2_selected_product_name")
        or item.get("scheme2_selected_product_code")
        or item.get("product_family")
        or item.get("product_code")
        or ""
    ).strip()
    product = re.sub(r"_(?:SINGLE|DOUBLE|DEFAULT)$", "", product, flags=re.IGNORECASE)
    material_code = str(item.get("material_code") or "").strip().upper()
    material = str(item.get("scheme2_selected_material") or material_code).strip()
    if material_code == "SUS304":
        material = "不锈钢304"
    elif material_code == "SUS316":
        material = "不锈钢316"
    surface = str(item.get("scheme2_selected_surface") or item.get("coating_type") or "").strip()
    color = str(item.get("display_color") or "").strip()
    order_quantity = max(1, int(_number(item.get("quantity", 1), 1)))
    attachment_names = []
    for attachment in item.get("attachments") or []:
        if not isinstance(attachment, dict):
            continue
        name = str(attachment.get("item_name") or attachment.get("name") or attachment.get("model_code") or "").strip()
        category = str(attachment.get("category_level1") or "").strip()
        if legacy and "照明灯/行程开关" in (name, category):
            model = str(attachment.get("model_code") or attachment.get("specification") or "").strip()
            if model and model != name:
                name = f"{name}（{model}）"
        elif not legacy:
            name, _spec, _light = _attachment_popup_text(attachment)
            # Retain popup order and quote-local names; models/sizes stay in
            # the cost details. Old names-only text is used for migration.
            name = re.sub(r"^柜体\s*\d+\s*[｜:：]\s*", "", name).strip()
        if name and not legacy and include_quantities:
            quantity = _attachment_popup_quantity(attachment) * order_quantity
            deduction = "（扣减）" if quantity < 0 else ""
            # The popup keeps per-cabinet/set counts; remarks show line totals.
            # Multiply only here, leaving attachment quantities/costs intact.
            attachment_names.append(f"{name}×{quantity}{deduction}")
        elif name and name not in attachment_names:
            attachment_names.append(name)
    attachments = "、".join(attachment_names) or "无附件"
    parts = [f"仿威图{product}柜", material, surface, color, attachments]
    return "，".join(part for part in parts if part) + "。"


def _scheme2_quote_remark(item, *, legacy=False, include_quantities=True):
    # Keep the two old spellings for saved-auto-text recognition only.
    if legacy or not include_quantities:
        return _previous_scheme2_quote_remark(item, legacy=legacy, include_quantities=include_quantities)
    return build_configuration_remark(item)


def _synchronize_export_remark(item, remark):
    """Keep the confirmed/exported remark fields on one authoritative value."""

    value = str(remark or "").strip()
    item["final_remark"] = value
    item["notes"] = value
    item["source_ocr_remark"] = value
    item["source_reviewed_remark"] = value
    if isinstance(item.get("quote_display"), dict):
        item["quote_display"]["remark"] = value


def _quote_item_remark(item, *, preserve_existing=False):
    """Use ordered configuration text; a complete manual override includes blanks."""
    if is_standalone(item):
        if item.get('quote_remark_manual') or preserve_existing:
            return str(item.get('final_remark') or '')
        row = (item.get('attachments') or [{}])[0]
        value = '，'.join(str(value) for value in (row.get('item_name'), item.get('specification')) if value and value not in ('—', '待完善'))
        _synchronize_export_remark(item, value)
        return value
    if preserve_existing and "final_remark" in item:
        return str(item.get("final_remark") or "")
    if "quote_remark_manual" not in item:
        prior = str(item.get("final_remark") or "").strip()
        # Recognize the previous generated wording without erasing unrelated
        # remarks already saved in old quotation snapshots.
        previous_automatic = {
            _scheme2_quote_remark(item, legacy=True),
            _scheme2_quote_remark(item, include_quantities=False),
            _previous_scheme2_quote_remark(item),
        }
        item["quote_remark_manual"] = bool(prior) and prior not in previous_automatic and not any(
            prior == build_configuration_remark(
                item, group_ganged=group_ganged, legacy_material_label=legacy_material_label,
                legacy_surface_priority=legacy_surface_priority,
            )
            for legacy_surface_priority in (False, True)
            for group_ganged, legacy_material_label in (
                (True, False), (False, False), (True, True), (False, True),
            )
        )
    value = str(item.get("final_remark") or "") if item["quote_remark_manual"] else _scheme2_quote_remark(item)
    _synchronize_export_remark(item, value)
    return str(item["final_remark"])


def _finish_add(window):
    if getattr(window, "_scheme2_calculation_paused", False):
        return
    source_route = window.stack.currentIndex()
    selected_thickness_coefficient = window.thickness_surcharge_coefficient_spin.value()
    before = len(getattr(window, "draft_items", []))
    editing = getattr(window, "_scheme2_edit_item", None)
    editing_index = next((index for index, row in enumerate(window.draft_items) if row is editing), None)
    window.add_current_to_summary()
    if len(getattr(window, "draft_items", [])) != before + 1:
        window.show_error("报价结果未能加入清单，请检查当前配置后重试。")
        return
    if source_route == OPTION_ROUTE and window.stack.currentIndex() != OPTION_ROUTE:
        window.show_section(OPTION_ROUTE)
    item = window.draft_items[-1]
    item["pricing_basis"] = PRICING_BASIS
    item["thickness_surcharge_coefficient"] = selected_thickness_coefficient
    _stamp_selected_product(window, item)
    if editing_index is not None:
        for key in ('quick_freight_fee', 'quick_freight_mode', 'quick_freight_basis'):
            if key in editing:
                item[key] = deepcopy(editing[key])
        window.draft_items.pop()
        window.draft_items[editing_index] = item
    window._scheme2_edit_item = None
    window._scheme2_new_quote_required = False
    item["name"] = window.scheme2_name_edit.text().strip() or item.get("model_code") or "未命名"
    item["scheme2_selected_material"] = window.material_combo.currentText().strip()
    item["scheme2_selected_surface"] = window.coating_combo.currentText().strip()
    item["display_color"] = window.scheme2_color_combo.currentText()
    if editing is not None:
        _quote_item_remark(editing)
    item["quote_remark_manual"] = bool(editing and editing.get("quote_remark_manual"))
    _synchronize_export_remark(item, editing.get("final_remark", "") if item["quote_remark_manual"] else _scheme2_quote_remark(item))
    pages = getattr(window, "_scheme2_drawing_pages", [])
    page_index = int(getattr(window, "_scheme2_drawing_page_index", -1))
    if 0 <= page_index < len(pages):
        page = pages[page_index]
        page["quoted"] = True
        item["source_path"] = page["source_path"]
        item["source_page_index"] = int(page["page_index"])
        item["source_page_number"] = int(page["page_index"]) + 1
        item["source_page_count"] = int(page["page_count"])
    item.setdefault("quick_discount", 1.0)
    active_settings = getattr(window, "_scheme2_active_settings", None)
    material_code = str(item.get("material_code") or "").strip().upper()
    item["scheme2_cost_settings"] = migrate_material_prices(active_settings or window.scheme2_defaults, material_code)
    if active_settings is None:
        item["scheme2_cost_settings"]["surface_price"] = _surface_default_price(
            item["scheme2_selected_surface"]
        )
    window._scheme2_active_settings = None
    window._scheme2_clear_attachments_on_return = True
    _clear_scheme2_attachments(window)
    _set_add_progress(window, 5, "已完成")
    timer = getattr(window, "_scheme2_add_elapsed_timer", None)
    if isinstance(timer, QTimer):
        timer.stop()
    window.scheme2_add_button.setText("已加入")
    _set_dirty(window, False)
    window.refresh_summary()
    _sync_scheme2_quoted_badge(window)
    _refresh_quote_page(window)
    target_row = editing_index if editing_index is not None else len(window.draft_items) - 1
    if target_row >= 0:
        window.summary_table.selectRow(target_row)
        # Highlighting emits cellChanged too; it is not a manual freight edit.
        with QSignalBlocker(window.summary_table):
            for column in range(window.summary_table.columnCount()):
                cell = window.summary_table.item(target_row, column)
                if cell is not None:
                    cell.setBackground(QColor("#EAF3DE"))
        QTimer.singleShot(1000, window.refresh_summary)


def _sync_completion(window):
    if getattr(window, "_scheme2_drawing_pages", None):
        _sync_scheme2_page_navigation(window)
        return
    drawings = [row for row in getattr(window, "recognized_drawings", []) if isinstance(row, dict)]
    total = sum(1 for row in drawings if row.get("verified") or row.get("confirmed") or row.get("candidate_id"))
    completed_keys = {
        item.get("source_candidate_id") or item.get("model_code") or id(item)
        for item in getattr(window, "draft_items", []) if isinstance(item, dict)
    }
    completed = min(len(completed_keys), total) if total else len(getattr(window, "draft_items", []))
    if hasattr(window, "scheme2_completion"):
        window.scheme2_completion.setText(f"已完成 {completed} / {total}")
    drawing = getattr(window, "_quote_drawing", None)
    if hasattr(window, "scheme2_recognition_status"):
        window.scheme2_recognition_status.setText("已识别：尺寸 / 材质 / 表面处理 / 颜色" if drawing else "请导入并确认图纸")


def _advance_to_next_drawing(window):
    if getattr(window, "_scheme2_advancing", False):
        return
    completed = {
        item.get("source_candidate_id") for item in getattr(window, "draft_items", [])
        if isinstance(item, dict) and item.get("source_candidate_id")
    }
    ready = getattr(window, "_drawing_ready", lambda _item: True)
    next_drawing = next((
        drawing for drawing in getattr(window, "recognized_drawings", [])
        if isinstance(drawing, dict)
        and drawing.get("candidate_id") not in completed
        and ready(drawing)
    ), None)
    if next_drawing is None:
        return
    window._scheme2_advancing = True
    try:
        window.active_drawing = next_drawing
        window.use_selected_drawing()
    finally:
        window._scheme2_advancing = False


def _install_shortcuts(window):
    shortcuts = []

    def bind(sequence, callback):
        shortcut = QShortcut(QKeySequence(sequence), window)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(callback)
        shortcuts.append(shortcut)

    def submit():
        if window.stack.currentIndex() != OPTION_ROUTE or getattr(window, "_quote_scheme_read_only", False):
            return
        focus = window.focusWidget()
        if focus is getattr(window, "scheme2_order_number", None):
            return
        if isinstance(focus, (QComboBox, QAbstractSpinBox)) or isinstance(
                focus.parentWidget() if focus is not None else None, QComboBox):
            return
        _calculate_and_add(window)

    def escape():
        overlay = getattr(window, "_scheme2_attachment_overlay", None)
        if overlay is not None and overlay.isVisible():
            overlay.reject()
        elif window.stack.currentIndex() == DETAIL_ROUTE:
            window.scheme2_close_detail()

    def shift_move(delta):
        if window.stack.currentIndex() == COST_ROUTE:
            window.move_selected_item(delta)

    bind("Ctrl+1", lambda: window.show_section(OPTION_ROUTE))
    bind("Ctrl+2", lambda: window.show_section(COST_ROUTE))
    bind("Ctrl+3", lambda: window.show_section(QUOTE_ROUTE))
    bind("Return", submit)
    bind("Enter", submit)
    bind("Escape", escape)
    bind("Shift+Up", lambda: shift_move(-1))
    bind("Shift+Down", lambda: shift_move(1))
    bind("Delete", lambda: _delete_selected(window) if window.stack.currentIndex() == COST_ROUTE else None)
    bind("Ctrl+D", lambda: _duplicate_selected(window) if window.stack.currentIndex() == COST_ROUTE else None)
    window.scheme2_shortcuts = shortcuts


def _scaled_style_metrics(style_sheet, scale):
    def replace(match):
        value = max(1.0, float(match.group(1)) * scale)
        formatted = str(int(round(value))) if value >= 2 else f"{value:.2f}".rstrip("0").rstrip(".")
        return f"{formatted}{match.group(2)}"

    return _STYLE_LENGTH_RULE.sub(replace, style_sheet)


def _scrollbar_style_sheet():
    """Shared logical-pixel targets: never shrink them with the page artwork."""
    return f"""
QScrollBar:vertical {{ background:{SCROLLBAR_COLORS['track']}; width:{SCROLLBAR_EXTENT}px; margin:0; border:0; }}
QScrollBar:horizontal {{ background:{SCROLLBAR_COLORS['track']}; height:{SCROLLBAR_EXTENT}px; margin:0; border:0; }}
QScrollBar::handle:vertical {{ background:{SCROLLBAR_COLORS['handle']}; min-height:{SCROLLBAR_HANDLE_MIN_LENGTH}px; border-radius:{SCROLLBAR_CORNER_RADIUS}px; }}
QScrollBar::handle:horizontal {{ background:{SCROLLBAR_COLORS['handle']}; min-width:{SCROLLBAR_HANDLE_MIN_LENGTH}px; border-radius:{SCROLLBAR_CORNER_RADIUS}px; }}
QScrollBar::handle:hover {{ background:{SCROLLBAR_COLORS['hover']}; }}
QScrollBar::handle:pressed {{ background:{SCROLLBAR_COLORS['pressed']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; border:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:{SCROLLBAR_COLORS['track']}; }}
QAbstractScrollArea::corner {{ background:{SCROLLBAR_COLORS['track']}; border:0; }}
"""


def _apply_proportional_scale(window):
    reference = getattr(window, "_scheme2_scale_reference", None)
    styles = getattr(window, "_scheme2_scale_styles", None)
    if reference is None or not styles:
        return 1.0
    scale = min(window.width() / max(1, reference.width()), window.height() / max(1, reference.height()))
    if abs(scale - float(getattr(window, "_scheme2_scale", 0.0))) < 0.01:
        return scale
    window._scheme2_scale = scale
    for widget, base_style in styles:
        style = _scaled_style_metrics(base_style, scale)
        if widget is window:
            # Apply after metric scaling, including to child dialogs/dropdowns.
            # Smaller windows must not make pointer targets harder to acquire.
            style += _scrollbar_style_sheet()
        widget.setStyleSheet(style)
    nav = getattr(window, "scheme2_nav", None)
    if nav is not None:
        nav.setFixedWidth(max(1, round(NAV_EXPANDED_WIDTH * scale)))
    sidebar = getattr(window, "scheme2_cost_sidebar", None)
    if sidebar is not None:
        sidebar.setFixedWidth(max(1, round(COST_SIDEBAR_WIDTH * scale)))
    company = getattr(window, "scheme2_company", None)
    if company is not None:
        company.setFixedHeight(max(1, round(COMPANY_COMBO_HEIGHT * scale)))
    quote_company_field = getattr(window, "scheme2_quote_company_field", None)
    if quote_company_field is not None:
        if getattr(window, 'quote_management', None) is not None:
            quote_company_field.setMinimumWidth(0); quote_company_field.setMaximumWidth(max(1, round(QUOTE_COMPANY_FIELD_WIDTH * scale)))
            quote_company_field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            quote_company_field.setFixedWidth(max(1, round(QUOTE_COMPANY_FIELD_WIDTH * scale)))
    cost_table = getattr(window, "summary_table", None)
    if isinstance(cost_table, QTableWidget):
        cost_table.horizontalHeader().setMinimumSectionSize(max(1, round(66 * scale)))
        for column, width in enumerate(COST_COLUMN_WIDTHS):
            cost_table.setColumnWidth(column, max(1, round(width * scale)))
    detail_table = getattr(window, "scheme2_detail_table", None)
    if isinstance(detail_table, QTableWidget):
        detail_table.horizontalHeader().setMinimumHeight(max(44, round(44 * scale)))
        detail_table.verticalHeader().setDefaultSectionSize(max(46, round(46 * scale)))
        for column, width in enumerate(DETAIL_COLUMN_WIDTHS):
            detail_table.setColumnWidth(column, max(1, round(width * scale)))
        for row in range(detail_table.rowCount()):
            detail_table.setRowHeight(row, max(46, round(46 * scale)))
    return scale


def _ensure_scheme2_action_dock(window):
    """Keep the scheme-2 primary actions outside the scrolling canvas.

    The option, cost and formal-quote pages are all children of ``mainScroll``.
    Their primary buttons used to disappear with the long page on short
    logical desktops.  Reparenting the existing buttons (without changing
    object names or signal connections) gives every route one fixed action
    row below the scroll area.
    """

    dock = getattr(window, "scheme2_action_dock", None)
    host = _ensure_quote_action_dock_host(window)
    if dock is not None:
        _position_scheme2_action_dock(window)
        return dock
    if host is None or host.layout() is None:
        return None

    _retire_quote_action_dock(window)

    actions = [
        (getattr(window, "scheme2_add_button", None), {OPTION_ROUTE}),
        (getattr(window, "scheme2_cost_generate", None), {COST_ROUTE}),
        (getattr(window, "scheme2_quote_print", None), {QUOTE_ROUTE}),
        (getattr(window, "scheme2_quote_export", None), {QUOTE_ROUTE}),
    ]
    actions = [(button, routes) for button, routes in actions if isinstance(button, QPushButton)]
    if not actions:
        return None

    dock = QFrame(host)
    dock.setObjectName("scheme2ActionDock")
    dock.setFixedHeight(SCHEME2_ACTION_DOCK_HEIGHT)
    dock_layout = QHBoxLayout(dock)
    dock_layout.setContentsMargins(8, SCHEME2_ACTION_DOCK_VERTICAL_MARGIN,
                                  8, SCHEME2_ACTION_DOCK_VERTICAL_MARGIN)
    dock_layout.setSpacing(6)
    label = QLabel("当前操作", dock)
    label.setObjectName("scheme2ActionDockLabel")
    dock_layout.addWidget(label)
    dock_layout.addStretch(1)
    entries = []
    for button, routes in actions:
        parent = button.parentWidget()
        parent_layout = parent.layout() if parent is not None else None
        if parent_layout is not None:
            parent_layout.removeWidget(button)
        button.setParent(dock)
        button.setMinimumHeight(SCHEME2_ACTION_BUTTON_MIN_HEIGHT)
        button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        dock_layout.addWidget(button)
        entries.append((button, routes))
    host.layout().addWidget(dock, 0)
    window.scheme2_action_dock = dock
    window.scheme2_action_dock_label = label
    window._scheme2_action_dock_entries = entries
    _position_scheme2_action_dock(window)
    return dock


def _position_scheme2_action_dock(window):
    dock = getattr(window, "scheme2_action_dock", None)
    if dock is None:
        return
    route = getattr(window, "stack", None).currentIndex() if getattr(window, "stack", None) is not None else -1
    visible = route in {OPTION_ROUTE, COST_ROUTE, QUOTE_ROUTE}
    manager = getattr(window, 'quote_management', None)
    if route == QUOTE_ROUTE and manager is not None:
        visible = False
    dock.setVisible(visible)
    entries = getattr(window, "_scheme2_action_dock_entries", ())
    button_height = max([SCHEME2_ACTION_BUTTON_MIN_HEIGHT, *(
        button.fontMetrics().height() + SCHEME2_ACTION_BUTTON_TEXT_PADDING
        for button, routes in entries if route in routes
    )])
    dock.setFixedHeight(max(SCHEME2_ACTION_DOCK_HEIGHT,
                           button_height + SCHEME2_ACTION_DOCK_VERTICAL_MARGIN * 2))
    for button, routes in entries:
        # QSS/fonts can scale with both the desktop DPI and window size.
        # Derive one common hit target instead of clipping text to 28px.
        button.setFixedHeight(button_height)
        button.setVisible(visible and route in routes)
    width = max(1, dock.width())
    label = getattr(window, "scheme2_action_dock_label", None)
    if isinstance(label, QLabel):
        label.setVisible(width >= 760)


def _set_cost_scroll_mode(window, main_scroll, active):
    """Let the cost table/sidebar own overflow, not the surrounding canvas."""
    if main_scroll is None or main_scroll.widget() is None:
        return
    saved = getattr(window, '_scheme2_cost_scroll_restore', None)
    if active:
        if saved is None:
            widgets = (main_scroll.widget(), window.stack.parentWidget(), window.stack)
            saved = [(widget, widget.sizePolicy().verticalPolicy(), widget.maximumHeight())
                     for widget in widgets]
            window._scheme2_cost_scroll_restore = saved
        main_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for widget, _policy, _maximum in saved:
            policy = widget.sizePolicy()
            # Hidden option pages have large size hints. They must not force
            # the cost canvas taller than its viewport after a route/size change.
            policy.setVerticalPolicy(QSizePolicy.Policy.Ignored)
            widget.setSizePolicy(policy)
            widget.setMinimumHeight(0)
            widget.setMaximumHeight(16777215)
        main_scroll.verticalScrollBar().setValue(0)
    elif saved is not None:
        for widget, vertical_policy, maximum in saved:
            policy = widget.sizePolicy()
            policy.setVerticalPolicy(vertical_policy)
            widget.setSizePolicy(policy)
            widget.setMaximumHeight(maximum)
        main_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        window._scheme2_cost_scroll_restore = None


def _apply_responsive(window):
    scale = _apply_proportional_scale(window)
    splitter = getattr(window, "scheme2_option_splitter", None)
    route = window.stack.currentIndex()
    width = window.width()
    option_page = window.stack.widget(OPTION_ROUTE)
    main_scroll = window.findChild(QScrollArea, "mainScroll")
    quote_management_route = route == QUOTE_ROUTE and getattr(window, 'quote_management', None) is not None
    viewport_route = route == COST_ROUTE or route == getattr(window, "quote_analysis_route", -1) or route == getattr(window, "contract_management_route", -1) or route == getattr(window, "attachment_maintenance_route", -1) or quote_management_route
    _set_cost_scroll_mode(window, main_scroll, viewport_route)
    # Create the fixed row before arranging cost actions so the cost grid
    # leaves its “生成报价单” button in that row.
    _ensure_scheme2_action_dock(window)
    if splitter is not None:
        if route != OPTION_ROUTE:
            option_page.setMinimumHeight(0)
            splitter.setMinimumHeight(0)
            for index in range(splitter.count()):
                splitter.widget(index).setMinimumHeight(0)
            window.stack.setMinimumHeight(0)
            if main_scroll is not None and main_scroll.widget() is not None:
                main_scroll.widget().setMinimumHeight(0)
                main_scroll.verticalScrollBar().setValue(0)
        elif width < 900:
            drawing = getattr(window, "scheme2_drawing_widget", None)
            form_widget = getattr(window, "scheme2_option_form_widget", None)
            if drawing is not None and form_widget is not None and splitter.widget(0) is not drawing:
                splitter.insertWidget(0, drawing)
                splitter.insertWidget(1, form_widget)
            splitter.setMaximumWidth(16777215)
            splitter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            if drawing is not None:
                drawing.setMinimumWidth(0)
                drawing.setMaximumWidth(16777215)
                drawing.setMaximumHeight(740)
            if form_widget is not None:
                form_widget.setMinimumWidth(0)
                form_widget.setMaximumWidth(16777215)
            splitter.setOrientation(Qt.Orientation.Vertical)
            option_page.setMinimumHeight(1320)
            splitter.setMinimumHeight(1220)
            window.stack.setMinimumHeight(1320)
            if main_scroll is not None and main_scroll.widget() is not None:
                main_scroll.widget().setMinimumHeight(1348)
            splitter.setSizes([700, 520])
        else:
            drawing = getattr(window, "scheme2_drawing_widget", None)
            form_widget = getattr(window, "scheme2_option_form_widget", None)
            if drawing is not None and form_widget is not None and splitter.widget(0) is not form_widget:
                splitter.insertWidget(0, form_widget)
                splitter.insertWidget(1, drawing)
            if drawing is not None:
                drawing.setMaximumHeight(16777215)
            splitter.setOrientation(Qt.Orientation.Horizontal)
            option_page.setMinimumHeight(0)
            splitter.setMinimumHeight(0)
            window.stack.setMinimumHeight(0)
            if main_scroll is not None and main_scroll.widget() is not None:
                main_scroll.widget().setMinimumHeight(0)
            form_min = max(1, round(340 * scale))
            form_max = max(form_min, round(420 * scale))
            form = min(form_max, max(form_min, (width - round(NAV_EXPANDED_WIDTH * scale)) // 3))
            splitter.widget(0).setMinimumWidth(form)
            splitter.widget(0).setMaximumWidth(form_max)
            splitter.setSizes([form, max(500, width - form - 100)])
    sidebar = getattr(window, "scheme2_cost_sidebar", None)
    compact_coefficients = getattr(window, "scheme2_compact_coefficients", None)
    if sidebar is not None and compact_coefficients is not None:
        # The coefficient editor now opens from the header; its backing
        # controls remain mounted but must never reserve cost-table width.
        sidebar.hide()
        compact_coefficients.hide()
        _layout_cost_actions(window, width < 900)
    cost_body = getattr(window, "scheme2_cost_page", None)
    if cost_body is not None:
        _layout_cost_selection_detail(window, max(1, width - round(NAV_EXPANDED_WIDTH * scale) - 28))
    detail_table = getattr(window, "scheme2_detail_table", None)
    if detail_table is not None:
        card_columns = {0, 1, 7, 8, 9}
        for column in range(detail_table.columnCount()):
            detail_table.setColumnHidden(column, width < 900 and column not in card_columns)
    empty = getattr(window, "scheme2_cost_empty", None)
    if empty is not None:
        empty.setGeometry(window.summary_table.viewport().rect())
    _retire_quote_action_dock(window)
    drawing = getattr(window, "scheme2_drawing_widget", None)
    preview = getattr(window, "quote_drawing_preview", None)
    canvas = getattr(preview, "canvas", None)
    if drawing is not None and canvas is not None and drawing.width() > 100:
        canvas_width = max(300, drawing.width() - 34)
        canvas_height = max(300, drawing.height() - DRAWING_VERTICAL_CHROME)
        canvas.setFixedSize(canvas_width, canvas_height)
        if preview.layout() is not None:
            preview.layout().setAlignment(canvas, Qt.AlignmentFlag.AlignHCenter)
    if getattr(window, "scheme2_add_progress", None) is not None:
        _refresh_add_progress_display(window)
    expand = getattr(window, "scheme2_expand_button", None)
    if expand is not None:
        expand.move(0, max(90, (window.height() - expand.height()) // 2))
        expand.raise_()
    host = window.stack.parentWidget()
    host_layout = host.layout() if host is not None else None
    if host_layout is not None:
        # Every route must consume the available height.  Pinning the option
        # page to the top leaves a grey strip when the window grows vertically.
        host_layout.setAlignment(window.stack, Qt.AlignmentFlag(0))
        if viewport_route and main_scroll is not None and main_scroll.widget() is not None:
            # Size the whole canvas to the viewport before laying out the
            # stack. No growing minimum based on the previous (larger) host:
            # that used to produce the second scrollbar and clipped actions.
            canvas = main_scroll.widget()
            if viewport_route:
                # Tables and tabs own scrolling. Keep the canvas within the
                # viewport so the fixed action dock cannot cover cost details.
                canvas.setMaximumHeight(main_scroll.viewport().height())
            else:
                # Restore an unconstrained canvas for any remaining viewport
                # route when switching directly from the analysis page.
                canvas.setMaximumHeight(16777215)
            canvas.resize(main_scroll.viewport().size())
            if canvas.layout() is not None:
                canvas.layout().invalidate()
                canvas.layout().activate()
        elif route != OPTION_ROUTE and main_scroll is not None and main_scroll.widget() is not None:
            main_scroll.widget().setMinimumHeight(main_scroll.viewport().height())
        host_layout.invalidate()
        host_layout.activate()
        margins = host_layout.contentsMargins()
        if route != OPTION_ROUTE and not viewport_route:
            window.stack.setMinimumHeight(max(
                0, host.height() - margins.top() - margins.bottom()
            ))
            window.stack.updateGeometry()
            current_page = window.stack.currentWidget()
            if current_page is not None:
                current_page.updateGeometry()
        target_height = max(
            window.stack.minimumHeight(),
            host.height() - margins.top() - margins.bottom(),
        )
        window.stack.setGeometry(
            margins.left(), margins.top(),
            max(0, host.width() - margins.left() - margins.right()),
            target_height,
        )
    _apply_navigation_state(window)
    _position_scheme2_action_dock(window)


def _typography_style_sheet():
    """Return the single semantic type scale used by all workbench routes."""

    return f"""
QMainWindow QWidget {{ font-family:{FONT_FAMILY_QSS}; font-size:{BODY_PX}px; font-weight:{REGULAR_WEIGHT}; }}
QMainWindow QPushButton, QMainWindow QToolButton {{ font-size:{BODY_PX}px; font-weight:{MEDIUM_WEIGHT}; }}
QLabel#scheme2SectionTitle, QLabel#scheme2PageTitle {{ font-size:{PAGE_TITLE_PX}px; font-weight:{SEMIBOLD_WEIGHT}; }}
QLabel#scheme2OptionGroupTitle, QLabel#scheme2SidebarTitle,
QLabel#scheme2DialogTitle, QLabel#scheme2DimensionTitle,
QLabel#scheme2ConfirmTitle, QLabel#scheme2AttachmentEditorTitle,
QLabel#scheme2AttachmentTitle {{ font-size:{SECTION_TITLE_PX}px; font-weight:{SEMIBOLD_WEIGHT}; }}
QFrame#navPanel QPushButton {{ font-size:{NAVIGATION_PX}px; font-weight:{MEDIUM_WEIGHT}; min-height:{NAV_BUTTON_HEIGHT}px; max-height:{NAV_BUTTON_HEIGHT}px; }}
QFrame#navPanel QPushButton:checked {{ font-weight:{SEMIBOLD_WEIGHT}; }}
QLabel#scheme2OptionLabel, QLabel#scheme2FieldLabel,
QLabel#scheme2GangedLabel {{ font-size:{FIELD_LABEL_PX}px; font-weight:{REGULAR_WEIGHT}; }}
QLabel#scheme2SidebarHint,
QLabel#scheme2DetailMeta {{ font-size:{LABEL_PX}px; font-weight:{REGULAR_WEIGHT}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox,
QFrame#scheme2OptionControlShell QLineEdit,
QFrame#scheme2OptionControlShell QComboBox,
QFrame#scheme2OptionControlShell QSpinBox,
QFrame#scheme2OptionControlShell QDoubleSpinBox,
QFrame#scheme2CostSidebar QDoubleSpinBox {{ font-size:{BODY_PX}px; font-weight:{REGULAR_WEIGHT}; }}
QDialog#scheme2CoefficientDialog QDoubleSpinBox {{ font-size:{BODY_PX}px; font-weight:{REGULAR_WEIGHT}; }}
QTableWidget#summaryTable, QTableWidget#scheme2DetailTable,
QTableWidget#scheme2AttachmentEditorTable {{ font-size:{TABLE_PX}px; font-weight:{REGULAR_WEIGHT}; }}
QHeaderView::section,
QTableWidget#scheme2AttachmentEditorTable QHeaderView::section {{ font-size:{TABLE_PX}px; font-weight:{SEMIBOLD_WEIGHT}; }}
QLabel#scheme2ServiceStatus, QLabel#scheme2ProvenancePending,
QLabel#scheme2ProvenanceAi, QLabel#scheme2ProvenanceManual,
QLabel#scheme2GangedAi, QLabel#scheme2AttachmentStatus,
QLabel#scheme2CompletionPill, QLabel#scheme2RecognitionStatus,
QLabel#scheme2QuotedBadge {{ font-size:{AUXILIARY_PX}px; }}
QLabel#scheme2ActionDockLabel {{ font-size:{LABEL_PX}px; font-weight:{SEMIBOLD_WEIGHT}; }}
"""


def _apply_palette(window):
    base_font = window.font()
    base_font.setFeature(QFont.Tag.fromString("tnum"), 1)
    window.setFont(base_font)
    scheme_style = """
QMainWindow QWidget { font-family:"Microsoft YaHei UI","Segoe UI"; font-size:13px; font-weight:400; color:#2A3541; }
QMainWindow, QWidget#scheme2OptionPage, QWidget#scheme2CostPage, QWidget#scheme2DetailPage { background:#FFFFFF; color:#2A3541; }
QMainWindow QPushButton { font-size:12px; font-weight:500; min-height:26px; max-height:26px; padding-top:0; padding-bottom:0; }
QLabel#scheme2ServiceStatus { color:#3B6D11; background:#EAF3DE; border-radius:7px; padding:5px 6px; font-size:11px; }
QDialog#scheme2ConfirmDialog { background:rgba(22,28,36,0.45); }
QDialog#scheme2DimensionDialog { background:rgba(22,28,36,0.45); }
QFrame#scheme2DimensionShell { background:#FFFFFF; border:0; border-radius:9px; }
QFrame#scheme2DimensionTitleBar { background:#FFFFFF; border:0; border-bottom:1px solid #E2E5E9; border-top-left-radius:9px; border-top-right-radius:9px; min-height:40px; }
QLabel#scheme2DimensionTitle { color:#1F3A6A; font-size:13px; font-weight:600; border:0; }
QToolButton#scheme2DimensionClose { color:#8A8A86; background:transparent; border:0; font-size:16px; }
QToolButton#scheme2DimensionClose:hover { color:#1C1C1E; }
QLineEdit#scheme2DimensionInput { background:#FFFFFF; border:1px solid #2563EB; border-radius:7px; padding:6px 10px; min-height:24px; }
QLabel#scheme2DimensionHint { color:#2A3541; font-size:13px; margin-left:16px; margin-right:16px; }
QPushButton#scheme2DimensionCancel { color:#1C1C1E; background:#FFFFFF; border:1px solid #C8CDD4; border-radius:7px; }
QPushButton#scheme2DimensionConfirm { color:#FFFFFF; background:#2563EB; border:1px solid #2563EB; border-radius:7px; font-weight:600; }
QPushButton#scheme2DimensionConfirm:disabled { background:#AFC7E8; border-color:#AFC7E8; }
QFrame#scheme2ConfirmShell { background:#FFFFFF; border:1px solid #D7DCE3; border-radius:8px; }
QFrame#scheme2ConfirmTitleBar { background:#FFFFFF; border:0; border-bottom:1px solid #E2E5E9; border-top-left-radius:8px; border-top-right-radius:8px; min-height:40px; }
QLabel#scheme2ConfirmTitle { color:#1F3A6A; font-size:13px; font-weight:600; border:0; }
QToolButton#scheme2ConfirmClose { color:#8A8A86; background:transparent; border:0; font-size:16px; }
QToolButton#scheme2ConfirmClose:hover { color:#1C1C1E; }
QLabel#scheme2ConfirmWarningIcon { color:#B55D08; background:#FFF4E5; border:1px solid #F2A33A; border-radius:17px; font-size:16px; }
QLabel#scheme2ConfirmMessage { color:#2A3541; background:transparent; border:0; font-size:13px; }
QPushButton#scheme2ConfirmReject { color:#1C1C1E; background:#FFFFFF; border:1px solid #C8CDD4; border-radius:6px; padding:0 14px; }
QPushButton#scheme2ConfirmDanger { color:#FFFFFF; background:#C9362B; border:1px solid #C9362B; border-radius:6px; padding:0 14px; font-weight:600; }
QPushButton#scheme2ConfirmDanger:hover { background:#B52E25; border-color:#B52E25; }
QScrollArea#scheme2OptionScroll, QWidget#scheme2OptionForm { background:#FFFFFF; border:0; }
QScrollArea#scheme2OptionScroll QScrollBar::add-line:vertical, QScrollArea#scheme2OptionScroll QScrollBar::sub-line:vertical { height:0; }
QFrame#scheme2DrawingShell { background:#EEF0F3; border-left:1px solid rgba(0,0,0,.12); }
QFrame#scheme2DrawingHeader { background:#FFFFFF; border-bottom:1px solid rgba(0,0,0,.12); }
QLabel#scheme2SectionTitle { font-size:16px; font-weight:600; color:#1F3A6A; }
QLabel#scheme2OptionGroupTitle { font-size:13px; font-weight:600; color:#1F3A6A; margin-top:3px; }
QLabel#scheme2OptionLabel { font-size:12px; font-weight:400; color:#3F5A82; }
QFrame#scheme2OptionControlShell { min-height:52px; background:#FFFFFF; border:1px solid rgba(0,0,0,.16); border-radius:11px; }
QFrame#scheme2OptionControlShell[schemeDropdown="true"] { border-color:#B8BEC7; border-radius:6px; }
QFrame#scheme2OptionControlShell[schemeDropdown="true"][popupOpen="true"] { border-color:#2563EB; }
QFrame#scheme2OptionControlShell[provenanceState="ai"] { background:#F6F7F9; }
QFrame#scheme2OptionControlShell[provenanceState="manual"] { background:#FAEEDA; border-color:#EF9F27; }
QFrame#scheme2OptionControlShell QLineEdit, QFrame#scheme2OptionControlShell QComboBox, QFrame#scheme2OptionControlShell QSpinBox, QFrame#scheme2OptionControlShell QDoubleSpinBox { background:transparent; border:0; border-radius:0; padding:8px 14px; min-height:34px; font-size:13px; font-weight:400; color:#2A3541; }
QFrame#scheme2OptionControlShell QComboBox::drop-down, QFrame#scheme2DoorValue QComboBox::drop-down { border:0; width:28px; }
QComboBox#scheme2ProductCombo[placeholderActive="true"] { color:#8A8A86; }
QAbstractItemView#scheme2OptionDropdown { background:#FFFFFF; color:#1C1C1E; border:1px solid #B8BEC7; border-radius:6px; outline:0; padding:0; selection-background-color:#F5F9FF; selection-color:#1C1C1E; }
QAbstractItemView#scheme2OptionDropdown::item { min-height:40px; padding:0; border:0; }
QComboBox#scheme2ColorCombo[manualEntry="true"] QLineEdit#scheme2ColorManualInput { background:transparent; border:0; padding:8px 14px; }
QLabel#scheme2ProvenancePending { font-size:10px; color:#8A8A86; }
QLabel#scheme2ProvenanceAi { font-size:10px; color:#3B6D11; background:transparent; padding:1px 5px; }
QLabel#scheme2ProvenanceManual { font-family:"Segoe UI Symbol","Microsoft YaHei UI"; font-size:10px; color:#854F0B; background:#FFFFFF; border-radius:12px; padding:4px 10px; }
QFrame#scheme2GangedRow { background:transparent; border:0; }
QLabel#scheme2GangedLabel { color:#3F5A82; font-size:12px; }
QFrame#scheme2GangedValue, QFrame#scheme2DoorValue { min-height:42px; background:#F6F7F9; border:1px solid rgba(0,0,0,.14); border-radius:10px; }
QFrame#scheme2GangedValue QLabel { font-size:13px; color:#2A3541; }
QLabel#scheme2GangedAi { color:#3B6D11; font-size:10px; }
QFrame#scheme2DoorValue QLabel { color:#5F5E5A; font-size:13px; }
QFrame#scheme2DoorValue QComboBox { background:transparent; border:0; min-height:30px; }
QFrame#scheme2AttachmentCard { background:#FFFFFF; border:1px solid #85B7EB; border-radius:8px; }
QFrame#scheme2AttachmentCard[provenanceState="manual"] { border-color:#F2A33A; }
QFrame#scheme2AttachmentSummary { background:transparent; border:0; }
QLabel#scheme2AttachmentEmpty { color:#8A8A86; background:transparent; border:0; font-size:13px; }
QLabel#scheme2AttachmentChip { color:#185FA5; background:#E6F1FB; border:0; border-radius:6px; padding:3px 8px; font-size:13px; }
QLabel#scheme2AttachmentChip[temporary="true"] { color:#854F0B; background:#FAEEDA; }
QFrame#scheme2AttachmentChipRow { background:transparent; border:0; }
QToolButton#scheme2AttachmentRemove { color:#B42318; background:transparent; border:0; padding:0; min-width:22px; min-height:22px; font-size:16px; }
QToolButton#scheme2AttachmentRemove:hover { background:#FEE4E2; border-radius:6px; }
QLabel#scheme2AttachmentStatus { color:#3B6D11; background:#EAF3DE; border:0; border-radius:9px; padding:2px 7px; font-size:10px; }
QLabel#scheme2AttachmentStatus[manual="true"] { color:#854F0B; background:#FAEEDA; }
QPushButton#scheme2AttachmentModify { color:#185FA5; background:transparent; border:0; padding:2px 0; min-height:22px; }
QPushButton#scheme2AttachmentModify:hover { color:#0B326B; text-decoration:underline; }
QFrame#scheme2AttachmentHeader { background:#E6F1FB; border:0; border-bottom:1px solid #85B7EB; }
QLabel#scheme2AttachmentTitle { color:#1F3A6A; font-size:13px; font-weight:600; }
QToolButton#scheme2AttachmentClose { color:#5F5E5A; background:transparent; border:0; border-radius:5px; font-size:18px; }
QToolButton#scheme2AttachmentClose:hover { color:#1C1C1E; background:#FFFFFF; }
QDialog#scheme2AttachmentOverlay { background:#FFFFFF; border:1px solid #85B7EB; }
QLabel#scheme2AttachmentHint { color:#5F5E5A; background:#F6F7F9; padding:8px 12px; border-bottom:1px solid rgba(0,0,0,.10); }
QScrollArea#scheme2AttachmentScroll, QWidget#scheme2AttachmentContent { background:#FFFFFF; border:0; }
QFrame#scheme2AttachmentCategory { background:#FFFFFF; border:1px solid rgba(0,0,0,.14); border-radius:7px; }
QFrame#scheme2AttachmentCategory[popupOpen="true"] { background:#F5F9FF; border-color:#85B7EB; }
QCheckBox#scheme2AttachmentDirect, QCheckBox#scheme2AttachmentCategoryCheck { color:#1C1C1E; min-height:28px; spacing:8px; }
QComboBox#scheme2AttachmentCombo { background:#FFFFFF; color:#1C1C1E; border:1px solid #B8BEC7; border-radius:6px; padding:6px 30px 6px 10px; min-height:32px; }
QComboBox#scheme2AttachmentCombo:focus, QComboBox#scheme2AttachmentCombo[popupOpen="true"] { border-color:#2563EB; }
QComboBox#scheme2AttachmentCombo:disabled { background:#F6F7F9; color:#8A8A86; border-color:#D7DCE3; }
QComboBox#scheme2AttachmentCombo::drop-down { border:0; width:28px; }
QAbstractItemView#scheme2AttachmentDropdown { background:#FFFFFF; color:#1C1C1E; border:1px solid #B8BEC7; border-radius:6px; outline:0; padding:0; selection-background-color:#F5F9FF; selection-color:#1C1C1E; }
QAbstractItemView#scheme2AttachmentDropdown::item { min-height:40px; padding:0; border:0; }
QDialogButtonBox#scheme2AttachmentActions { background:#FFFFFF; border-top:1px solid rgba(0,0,0,.12); padding:9px 10px; }
QPushButton#scheme2AttachmentCancel { color:#185FA5; background:#FFFFFF; border:1px solid #85B7EB; border-radius:7px; padding:0 16px; }
QWidget#scheme2DrawingCanvas { background:#FFFFFF; border:1px solid rgba(0,0,0,.24); }
QFrame#navPanel { background:#DCE8F7; border:1px solid #BBD0EA; border-top-left-radius:13px; border-bottom-left-radius:13px; border-top-right-radius:0; border-bottom-right-radius:0; }
QFrame#scheme2NavBrand { background:transparent; border:0; }
QLabel#scheme2NavLogo { background:#2563EB; color:#FFFFFF; border-radius:6px; font-size:11px; font-weight:600; }
QLabel#scheme2NavTitle { color:#1F3A6A; font-size:13px; font-weight:600; }
QFrame#navPanel QPushButton { color:#0B326B; border:0; border-radius:8px; padding:0 10px; text-align:left; font-weight:500; }
QFrame#navPanel QPushButton:checked { color:#FFFFFF; background:#2563EB; }
QPushButton#scheme2CollapseButton { color:#5A7AAB; background:transparent; border:0; padding:0; text-align:center; font-size:13px; }
QPushButton#scheme2CollapseButton:hover { background:#E6F1FB; }
QFrame#scheme2CostSidebar { background:#DCE8F7; border-right:1px solid #BBD0EA; }
QScrollArea#scheme2CoefficientScroll, QScrollArea#scheme2CoefficientScroll > QWidget > QWidget { background:transparent; }
QFrame#scheme2CostSidebar QDoubleSpinBox { background:#FFFFFF; color:#2A3541; border:1px solid #BBD0EA; border-radius:7px; padding:1px 22px 1px 7px; min-height:28px; font-size:13px; font-weight:400; }
QFrame#scheme2CostSidebar QDoubleSpinBox:focus { border-color:#2563EB; }
QPushButton#scheme2CostEditCoefficients { color:#185FA5; background:#E6F1FB; border:1px solid #85B7EB; border-radius:6px; padding:0 15px; }
QPushButton#scheme2CostEditCoefficients:disabled { color:#8A8A86; background:#F6F7F9; border-color:#D7DCE3; }
QDialog#scheme2CoefficientDialog { background:rgba(22,28,36,0.45); }
QFrame#scheme2CoefficientShell { background:#FFFFFF; border:1px solid #B8C7D3; border-radius:8px; }
QFrame#scheme2CoefficientHeader { background:#E6F1FB; border:0; border-bottom:1px solid #BBD0EA; }
QLabel#scheme2CoefficientTitle { color:#1F3A6A; font-size:16px; font-weight:600; }
QToolButton#scheme2CoefficientClose { color:#5F6F82; background:transparent; border:0; font-size:18px; }
QToolButton#scheme2CoefficientClose:hover { color:#1C1C1E; }
QDoubleSpinBox#scheme2CoefficientInput { background:#FFFFFF; color:#2A3541; border:1px solid #BBD0EA; border-radius:6px; padding:1px 22px 1px 7px; min-height:30px; }
QDoubleSpinBox#scheme2CoefficientInput:focus { border-color:#2563EB; }
QFrame#scheme2CoefficientFooter { background:#FFFFFF; border:0; border-top:1px solid #E2E9F1; }
QPushButton#scheme2CoefficientCancel { color:#185FA5; background:#FFFFFF; border:1px solid #BBD0EA; border-radius:6px; padding:0 17px; }
QPushButton#scheme2CoefficientConfirm { color:#FFFFFF; background:#2563EB; border:1px solid #2563EB; border-radius:6px; padding:0 17px; }
QFrame#scheme2CompactCoefficients { background:#DCE8F7; border:1px solid #BBD0EA; border-radius:7px; }
QFrame#scheme2CostBody { background:#FFFFFF; }
QFrame#scheme2CostSelectionDetail { background:#FFFFFF; border:1px solid #D1DFED; }
QFrame#scheme2CostSelectionHeader { background:#FFFFFF; border:0; }
QLabel#scheme2CostSelectionTitle { color:#1F3A6A; font-size:14px; font-weight:600; }
QLabel#scheme2CostSelectionContext { color:#5A779B; font-size:12px; }
QWidget#scheme2CostSelectionMetrics, QWidget#scheme2CostSelectionGroup { background:#FFFFFF; }
QFrame#scheme2CostSelectionDivider { color:#BBD0EA; background:#BBD0EA; border:0; }
QLabel#scheme2CostSelectionQuickTitle { color:#2563EB; font-size:15px; font-weight:600; }
QLabel#scheme2CostSelectionFormulaTitle { color:#1F3A6A; font-size:15px; font-weight:600; }
QFrame#scheme2CostSelectionMetric { background:#FFFFFF; border:0; }
QLabel#scheme2CostSelectionMetricLabel { color:#1F3A6A; font-size:12px; }
QLabel#scheme2CostSelectionMetricValue { color:#1F3A6A; font-size:13px; font-weight:500; }
QPushButton#scheme2CostSelectionPriceLink { color:#185FA5; background:transparent; border:0; border-radius:0; padding:0; min-height:0; text-align:left; font-size:13px; font-weight:500; text-decoration:underline; }
QPushButton#scheme2CostSelectionPriceLink:hover, QPushButton#scheme2CostSelectionPriceLink:focus { color:#2563EB; background:#E6F1FB; }
QPushButton#scheme2CostSelectionPriceLink:disabled { color:#1F3A6A; background:transparent; text-decoration:none; }
QFrame#scheme2QuoteCompanyField { background:transparent; border:0; }
QFrame#scheme2UndoBar { background:#E6F1FB; border:1px solid #85B7EB; border-radius:7px; }
QLabel#scheme2EmptyState { color:#8A8A86; background:#FFFFFF; font-size:13px; }
QLabel#scheme2PageTitle { font-size:16px; font-weight:600; color:#1F3A6A; }
QLabel#scheme2DialogTitle { font-size:13px; font-weight:600; color:#1F3A6A; padding-bottom:4px; }
QDialog#scheme2AttachmentEditorDialog { background:transparent; }
QFrame#scheme2AttachmentEditorShell { background:#FFFFFF; border:1px solid #B8BEC7; border-radius:14px; }
QFrame#scheme2AttachmentEditorHeader { background:#F6F7F9; border:0; border-bottom:1px solid #D7DCE3; min-height:40px; }
QLabel#scheme2AttachmentEditorTitle { color:#1F3A6A; font-size:13px; font-weight:600; border:0; }
QToolButton#scheme2AttachmentEditorClose { color:#8A8A86; background:transparent; border:0; font-size:18px; }
QToolButton#scheme2AttachmentEditorClose:hover { color:#C62828; }
QTableWidget#scheme2AttachmentEditorTable { background:#FFFFFF; alternate-background-color:#FFFFFF; border:0; gridline-color:transparent; outline:0; }
QTableWidget#scheme2AttachmentEditorTable::item { padding:6px 8px; border:0; border-bottom:1px solid #D7DCE3; }
QTableWidget#scheme2AttachmentEditorTable::item:selected { color:#1C1C1E; background:#E6F1FB; }
QTableWidget#scheme2AttachmentEditorTable { font-size:12px; color:#2A3541; }
QTableWidget#scheme2AttachmentEditorTable QHeaderView::section { background:#2563EB; color:#FFFFFF; border:0; border-bottom:1px solid #D7DCE3; padding:7px 8px; font-size:12px; font-weight:600; }
QSpinBox#scheme2AttachmentEditorQuantity { background:transparent; border:0; border-bottom:1px solid #5F5E5A; border-radius:0; padding:2px; min-height:24px; }
QDoubleSpinBox#scheme2AttachmentEditorAmount { color:#1C1C1E; background:transparent; border:0; border-bottom:1px solid #5F5E5A; border-radius:0; padding:2px 15px 2px 2px; min-height:24px; }
QDoubleSpinBox#scheme2AttachmentEditorAmount:focus { border-bottom:2px solid #2563EB; }
QDoubleSpinBox#scheme2AttachmentEditorAmount[pending="true"] { color:#C62828; background:#FAEEDA; }
QComboBox#scheme2AttachmentModelCombo { background:#FFFFFF; color:#1C1C1E; border:1px solid #B8BEC7; border-radius:6px; padding:4px 24px 4px 8px; min-height:24px; }
QComboBox#scheme2AttachmentModelCombo:focus, QComboBox#scheme2AttachmentModelCombo:on { border-color:#2563EB; }
QComboBox#scheme2AttachmentModelCombo::drop-down { border:0; width:24px; }
QAbstractItemView#scheme2AttachmentModelDropdown { background:#FFFFFF; color:#1C1C1E; border:1px solid #B8BEC7; outline:0; selection-background-color:#F5F9FF; selection-color:#1C1C1E; }
QAbstractItemView#scheme2AttachmentModelDropdown::item { min-height:34px; padding:0 8px; }
QDialog#scheme2DiscountDialog { background:transparent; }
QFrame#scheme2DiscountShell { background:#FFFFFF; border:1px solid #B8BEC7; border-radius:14px; }
QFrame#scheme2DiscountHeader { background:#F6F7F9; border:0; border-bottom:1px solid #D7DCE3; }
QToolButton#scheme2DiscountClose { background:transparent; color:#8A8A86; border:0; font-size:18px; }
QToolButton#scheme2DiscountClose:hover { color:#1C1C1E; }
QLabel#scheme2DiscountBase, QLabel#scheme2DiscountPreviewValue { font-weight:600; }
QLabel#scheme2DiscountHint { color:#2A3541; font-size:13px; }
QDoubleSpinBox#scheme2DiscountInput { min-height:30px; border:1px solid #D7DCE3; border-radius:9px; padding:5px 10px; }
QDoubleSpinBox#scheme2DiscountInput:focus { border:1px solid #2563EB; }
QFrame#scheme2DiscountPreview { min-height:36px; color:#185FA5; background:#E6F1FB; border:1px solid #85B7EB; border-radius:8px; }
QFrame#scheme2DiscountPreview QLabel { color:#185FA5; }
QPushButton#scheme2DiscountCancel { color:#5F5E5A; background:#FFFFFF; border:1px solid #D7DCE3; border-radius:7px; padding:0 16px; }
QLabel#scheme2SidebarTitle { font-size:13px; font-weight:600; color:#1F3A6A; background:transparent; border:0; padding:0; }
QLabel#scheme2FieldLabel, QLabel#scheme2SidebarHint { font-size:12px; font-weight:400; color:#3F5A82; }
QLabel#scheme2Hint { color:#2A3541; font-size:13px; }
QLabel#scheme2CompletionPill { color:#185FA5; background:#E6F1FB; border:1px solid #85B7EB; border-radius:12px; padding:4px 10px; font-size:10px; }
QLabel#scheme2QuotedBadge { color:#B42318; background:#FEE4E2; border:1px solid #FDA29B; border-radius:10px; padding:3px 9px; font-weight:600; }
QLabel#scheme2RecognitionStatus { color:#3B6D11; }
QPushButton#scheme2PrimaryAction { color:#FFFFFF; background:#2563EB; border:1px solid #2563EB; border-radius:7px; padding:0 16px; font-weight:500; }
QPushButton#scheme2PrimaryAction:hover { background:#1D4ED8; }
QPushButton#scheme2PrimaryAction:disabled { background:#AFC7E8; border-color:#AFC7E8; }
QPushButton#scheme2PrimaryGhost, QPushButton#scheme2CollapseButton, QPushButton#scheme2ExpandButton { color:#185FA5; background:#E6F1FB; border:1px solid #85B7EB; border-radius:6px; padding:0 10px; }
QFrame#scheme2RecognitionFooter { background:#FFFFFF; border-top:1px solid rgba(0,0,0,.12); }
QFrame#scheme2ActionDock { background:#FFFFFF; border:1px solid #B8C7D3; border-radius:8px; }
QLabel#scheme2ActionDockLabel { color:#3F5A82; font-weight:600; padding-left:4px; }
QTableWidget#summaryTable, QTableWidget#scheme2DetailTable { background:#FFFFFF; color:#2A3541; alternate-background-color:#F6F7F9; border:1px solid rgba(0,0,0,.12); border-radius:8px; gridline-color:rgba(0,0,0,.12); font-size:12px; font-weight:400; }
QTableWidget#summaryTable::item:selected, QTableWidget#scheme2DetailTable::item:selected { background:#E6F1FB; color:#1C1C1E; }
QTableWidget#summaryTable::item:hover { background:#F5F9FF; }
QTableWidget#scheme2DetailTable { alternate-background-color:#F6F7F9; }
QTableWidget#scheme2DetailTable::item { padding:5px 7px; }
QLabel#scheme2DetailMeta { color:#8A8A86; font-size:12px; }
QDoubleSpinBox#scheme2DetailFactor { background:transparent; border:0; border-bottom:1px solid #185FA5; border-radius:0; padding:2px 1px; min-height:24px; }
QDoubleSpinBox#scheme2DetailFactor:focus { border-bottom:2px solid #2563EB; }
QHeaderView::section { background:#2563EB; color:#FFFFFF; border:0; border-bottom:1px solid rgba(0,0,0,.12); padding:7px 8px; font-size:12px; font-weight:600; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background:#FFFFFF; color:#2A3541; border:1px solid rgba(0,0,0,.18); border-radius:7px; padding:5px 7px; min-height:22px; font-size:13px; font-weight:400; }
QComboBox[scheme2Multiline="true"] { padding:4px 5px; }
QAbstractItemView#scheme2CompanyDropdown { min-width:320px; background:#FFFFFF; color:#1C1C1E; border:1px solid #B8BEC7; outline:0; padding:0; }
QAbstractItemView#scheme2CompanyDropdown::item { min-height:40px; padding:0; border:0; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:#2563EB; }
QProgressBar#scheme2AddProgress { border:0; border-radius:5px; text-align:center; min-height:20px; }
QProgressBar#scheme2AddProgress::chunk { border-radius:5px; }
"""
    scheme_style += progress_color_style('QProgressBar#scheme2AddProgress')
    window.setStyleSheet(window.styleSheet() + scheme_style + _typography_style_sheet())
    tabular_tag = QFont.Tag.fromString("tnum")
    for control_type in (QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTableWidget):
        for control in window.findChildren(control_type):
            control_font = control.font()
            control_font.setFeature(tabular_tag, 1)
            control.setFont(control_font)


def install_scheme2_ui(namespace):
    """Install the approved two-page UI after all legacy compatibility layers."""

    cls = namespace["MainWindow"]
    if getattr(cls, "_scheme2_ui_installed", False):
        return
    cls._scheme2_ui_installed = True
    remark_builder = namespace.get("build_standardized_quote_remark")
    if callable(remark_builder) and not getattr(remark_builder, "_scheme2_color_installed", False):
        def build_remark_with_color(item, raw_remark):
            remark = remark_builder(item, raw_remark)
            color = str(item.get("display_color") or "").strip() if isinstance(item, dict) else ""
            if color and color not in str(remark or ""):
                remark = f"{str(remark or '').rstrip('。；; ')}；颜色：{color}。"
            return remark

        build_remark_with_color._scheme2_color_installed = True
        namespace["build_standardized_quote_remark"] = build_remark_with_color
    api_worker = namespace.get("ApiWorker")
    cls._standalone_worker_class = api_worker
    if api_worker is not None and not getattr(api_worker, "_scheme2_fields_installed", False):
        original_worker_run = api_worker.run

        def worker_run(worker):
            # Catalogue/health GETs can run while the core window is starting;
            # they do not use pricing controls or calculation overrides.
            if str(getattr(worker, "method", "POST")).upper() == "GET":
                return original_worker_run(worker)
            payload = getattr(worker, "payload", None)
            # The cost popup already supplies the selected quote row's prices.
            # Reopening a different configuration must not overwrite them.
            if (str(getattr(worker, "url", "")).endswith("/api/attachments/preview")
                    and isinstance(payload, dict) and payload.get("pricing_basis")):
                return original_worker_run(worker)
            owner = worker.parent()
            if isinstance(payload, dict) and owner is not None and hasattr(owner, "scheme2_defaults"):
                values = getattr(owner, "_scheme2_active_settings", None) or owner.scheme2_defaults
                material_code = str(payload.get("material_code") or "").strip().upper()
                coating = (
                    owner.coating_combo.currentText().strip()
                    if isinstance(getattr(owner, "coating_combo", None), QComboBox)
                    else str(payload.get("coating_type") or "").strip()
                )
                updates = {
                    "pricing_basis": PRICING_BASIS,
                    "galvanized_sheet_unit_price_override": values["galvanized_price"],
                    "carbon_steel_unit_price_override": values["carbon_price"],
                    "surface_treatment_unit_price_override": (
                        values["surface_price"]
                        if getattr(owner, "_scheme2_active_settings", None) is not None
                        else _surface_default_price(coating)
                    ),
                }
                if material_code in STAINLESS_DEFAULT_PRICES:
                    updates["material_unit_price_override"] = material_unit_price(values, material_code)
                else:
                    updates["material_unit_price_override"] = values["carbon_price"]
                pages = getattr(owner, "_scheme2_drawing_pages", [])
                page_index = int(getattr(owner, "_scheme2_drawing_page_index", -1))
                if 0 <= page_index < len(pages):
                    page = pages[page_index]
                    updates["drawing_context"] = {
                        "source_name": Path(page["source_path"]).name,
                        "page_number": int(page["page_index"]) + 1,
                        "page_count": int(page["page_count"]),
                    }
                updates["thickness_surcharge_coefficient"] = owner.thickness_surcharge_coefficient_spin.value()
                payload.update(updates)
                if isinstance(payload.get("attachment"), dict):
                    payload["attachment"]["pricing_basis"] = PRICING_BASIS
            return original_worker_run(worker)

        api_worker.run = worker_run
        api_worker._scheme2_fields_installed = True

    original_init = cls.__init__
    original_resize = cls.resizeEvent
    original_close = cls.closeEvent
    original_section = cls.show_section
    original_show_result = cls.show_result
    original_show_error = cls.show_error
    original_refresh = cls.refresh_summary
    original_apply_drawing = cls._apply_confirmed_drawing_to_quote
    original_add = cls.add_current_to_summary
    original_calculate = cls.calculate
    original_load_draft_item = cls.load_draft_item
    original_confirm_and_export = cls.confirm_and_export
    original_company_catalog_loaded = getattr(cls, "company_catalog_loaded", None)
    original_load_catalogs = cls.load_catalogs

    def load_catalogs(window, *args, **kwargs):
        if not window._scheme2_ui_ready:
            window._scheme2_catalog_load_pending = True
            return
        return original_load_catalogs(window, *args, **kwargs)

    def init(window, *args, **kwargs):
        # The core constructor requests catalogues before the option page and
        # its pricing controls exist. Start them on the next event-loop turn,
        # after the outer name/session and management wrappers have finished.
        window._scheme2_ui_ready = False
        window._scheme2_catalog_load_pending = False
        window._scheme2_add_after_calculate = False
        window._scheme2_edit_item = None
        window._scheme2_new_quote_required = False
        window._scheme2_detail_item = None
        window._scheme2_active_settings = None
        window._scheme2_attachments_manual = False
        window._attachment_names_manual_only = False
        window._scheme2_drawing_pages = []
        window._scheme2_drawing_page_index = -1
        window._scheme2_page_worker = None
        window._scheme2_recognition_key = None
        window._scheme2_recognition_tools = namespace["DrawingRecognitionTools"]
        window._scheme2_specification_parser = namespace.get("parse_review_specification")
        window._scheme2_candidate_builder = namespace.get("build_review_candidates")
        window._scheme2_api_worker_class = namespace.get("ApiWorker")
        window._scheme2_accept_paths = namespace["ImportDropZone"].accepted_paths
        window.scheme2_defaults = {
            "galvanized_price": 4.55, "carbon_price": 4.20, "waste_factor": 1.20,
            "stainless_304_price": STAINLESS_DEFAULT_PRICES["SUS304"],
            "stainless_316_price": STAINLESS_DEFAULT_PRICES["SUS316"],
            "material_difference": DEFAULT_MATERIAL_DIFFERENCE_UNIT_PRICE,
            "labor_discount": 1.0, "surface_price": 26.0,
        }
        original_init(window, *args, **kwargs)
        window.quote_export_items_snapshot = MethodType(
            lambda owner: _quote_export_items_snapshot(owner), window
        )
        window.setWindowTitle(WORKBENCH_WINDOW_TITLE)
        window._scheme2_add_started_at = None
        window._scheme2_add_elapsed_timer = QTimer(window)
        window._scheme2_add_elapsed_timer.setInterval(100)
        window._scheme2_add_elapsed_timer.timeout.connect(lambda: _refresh_add_progress_display(window))
        window._scheme2_recognition_started_at = None
        window._scheme2_recognition_elapsed_timer = QTimer(window)
        window._scheme2_recognition_elapsed_timer.setInterval(100)
        window._scheme2_recognition_elapsed_timer.timeout.connect(
            lambda: _sync_scheme2_page_navigation(window)
        )
        # Let the shared monitor re-run this route's responsive pass after a
        # monitor move or a logical-DPI/work-area change.
        window._scheme2_responsive_callback = lambda: _apply_responsive(window)
        window.statusBar().hide()
        old_cost_page = window.stack.widget(COST_ROUTE)
        window.stack.removeWidget(old_cost_page)
        old_cost_page.setParent(window)
        old_cost_page.hide()
        window._scheme2_retired_pages = [old_cost_page]
        window.stack.insertWidget(COST_ROUTE, _build_cost_page(window))
        old_quote_page = window.stack.widget(QUOTE_ROUTE)
        window.stack.removeWidget(old_quote_page)
        old_quote_page.setParent(window)
        old_quote_page.hide()
        window._scheme2_retired_pages.append(old_quote_page)
        window.stack.insertWidget(QUOTE_ROUTE, _build_quote_page(window))
        detail = _build_detail_page(window)
        while window.stack.count() < DETAIL_ROUTE:
            window.stack.addWidget(QWidget())
        window.stack.insertWidget(DETAIL_ROUTE, detail)
        _configure_navigation(window)
        _configure_option_page(window, namespace)
        _register_order_workspace_file_type()
        window._scheme2_loading_order = False
        window._scheme2_order_save_worker = None
        window._scheme2_order_load_worker = None
        window._scheme2_order_save_timer = QTimer(window)
        window._scheme2_order_save_timer.setSingleShot(True)
        window._scheme2_order_save_timer.setInterval(600)
        window._scheme2_order_save_timer.timeout.connect(lambda: _save_order_workspace(window))
        for control in (
            window.scheme2_name_edit, window.quote_spec_edit, window.product_combo,
            window.quantity_spin, window.cabinet_body_thickness_spin, window.material_combo,
            window.coating_combo, window.scheme2_color_combo, window.single_door_combo,
            window.double_door_combo, window.front_door_combo, window.rear_door_combo, window.scheme2_company,
        ):
            signal = (getattr(control, "textChanged", None)
                      or getattr(control, "currentTextChanged", None)
                      or getattr(control, "valueChanged", None))
            if signal is not None:
                signal.connect(lambda *_: _schedule_order_workspace_save(window))
        # Preserve route indices while removing the retired recognition and
        # cabinet-review pages from the live interface.  Their nonvisual
        # controller widgets are still used by quote/history payload builders,
        # so keep the page objects alive instead of deleting their children.
        for route in (0, 4):
            retired = window.stack.widget(route)
            placeholder = QWidget()
            placeholder.setObjectName("retiredWorkbenchRoute")
            window.stack.removeWidget(retired)
            retired.setParent(window)
            retired.setObjectName("retiredWorkbenchControllerHost")
            retired.setAccessibleName("")
            retired.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            retired.setMaximumSize(0, 0)
            retired.hide()
            window._scheme2_retired_pages.append(retired)
            window.stack.insertWidget(route, placeholder)
        preview = getattr(window, "quote_drawing_preview", None)
        if preview is not None:
            try:
                preview.return_to_recognition.disconnect()
            except RuntimeError:
                pass
            preview.return_to_recognition.connect(lambda: window.show_section(OPTION_ROUTE))
        _install_shortcuts(window)
        _apply_palette(window)
        window.scheme2_company.setFixedHeight(COMPANY_COMBO_HEIGHT)
        window._scheme2_scale_reference = QSize(window.width(), window.height())
        window._scheme2_scale_styles = [
            (widget, widget.styleSheet())
            for widget in (window, *window.findChildren(QWidget))
            if widget.styleSheet()
        ]
        window._scheme2_scale = 0.0
        window.refresh_summary()
        window.show_section(OPTION_ROUTE)
        _set_dirty(window, False)
        _apply_responsive(window)
        # scheme2_ui is installed after layout_refresh.  Reapply the shared
        # screen constraint here so the final wrapper cannot overwrite it
        # with a fixed 1024x700 minimum.
        _fit_window_minimum_to_screen(window)
        _position_scheme2_action_dock(window)
        from quote_document_progress import QuoteDocumentProgress
        window._scheme2_document_controller = QuoteDocumentProgress(window, namespace, sys.modules[__name__])
        startup_workspace = next((
            argument for argument in sys.argv[1:]
            if str(argument).lower().endswith(ORDER_WORKSPACE_SUFFIX)
            and Path(argument).is_file()
        ), None)
        if startup_workspace:
            QTimer.singleShot(0, lambda path=startup_workspace: _open_order_workspace_file(window, path))
        window._scheme2_ui_ready = True
        if window._scheme2_catalog_load_pending:
            window._scheme2_catalog_load_pending = False
            QTimer.singleShot(0, window.load_catalogs)

    def resize(window, event):
        original_resize(window, event)
        QTimer.singleShot(0, lambda: _apply_responsive(window))

    def confirm_and_export(window):
        _sync_export_company(window)
        had_override = "validate_export_environment" in window.__dict__
        previous = window.__dict__.get("validate_export_environment")
        window.validate_export_environment = MethodType(lambda _self: None, window)
        try:
            return _call_core_confirm_and_export_with_snapshot(
                window, lambda: original_confirm_and_export(window)
            )
        finally:
            if had_override:
                window.validate_export_environment = previous
            else:
                del window.validate_export_environment

    def close(window, event):
        if getattr(window, "_scheme2_match_workers", []):
            window._scheme2_match_close_requested = True
            event.ignore()
            _defer_discard_close(window)
            return
        if getattr(window, "_scheme2_paused_quote_workers", set()):
            window._scheme2_close_after_quote_pause = True
            window.risk_label.setText("正在等待已暂停的网络请求结束后安全关闭客户端…")
            event.ignore()
            _defer_discard_close(window)
            return
        worker = getattr(window, "_scheme2_page_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            event.ignore()
            _defer_discard_close(window)
            return
        if (getattr(window, "_scheme2_dirty", False) and window.isVisible()
                and not getattr(window, "_scheme2_discard_close_approved", False)):
            if not _confirm_discard_unsaved(window):
                window._scheme2_close_after_workspace_save = False
                event.ignore()
                return
            window._scheme2_discard_close_approved = True
        original_close(window, event)
        if event.isAccepted():
            _finish_discard_close(window)
        else:
            _defer_discard_close(window)

    def section(window, index):
        if index in (0, 4):
            index = OPTION_ROUTE
        previous_index = window.stack.currentIndex()
        if index == COST_ROUTE:
            if _received_cost_view(window): window.quote_management.delivery.render_cost()
            else: window.refresh_summary()
            if previous_index != COST_ROUTE and not _received_cost_view(window):
                _select_cost_item_for_current_material(window)
        elif index == QUOTE_ROUTE:
            _refresh_quote_page(window)
        result = original_section(window, index)
        if index == OPTION_ROUTE and hasattr(window, "quote_right_stack"):
            window.quote_right_stack.setCurrentIndex(0)
        if index == OPTION_ROUTE:
            QTimer.singleShot(0, lambda: _restore_scheme2_drawing_on_option_page(window))
        _sync_completion(window)
        _apply_responsive(window)
        QTimer.singleShot(0, lambda: _apply_responsive(window))
        _schedule_order_workspace_save(window)
        return result

    def show_result(window, payload, *args, **kwargs):
        if getattr(window, "_scheme2_calculation_paused", False) or (isinstance(payload, dict)
                and payload.get("_client_calculation_epoch", getattr(window, "_scheme2_calculation_epoch", 0))
                != getattr(window, "_scheme2_calculation_epoch", 0)):
            return
        current, rejection = check_quote_response(window, payload)
        if not current:
            return
        if rejection:
            settle_quote_request(window, "rejected")
            window.show_error(rejection)
            return
        product = str(window.selected_product_code() or '').upper()
        needs_comparison = bool(re.fullmatch(r'(JS|JA|JE|JP|JM)(?:_(?:SINGLE|DOUBLE))?', product)) and window.cabinet_body_thickness_spin.value() > 1.5
        if needs_comparison and not (payload.get('formula_cost') or {}).get('thickness_comparison'):
            settle_quote_request(window, "rejected")
            window.show_error("API未提供输入料厚与1.5mm的成本计价重量对照，请更新API后重新计算。")
            return
        previous = getattr(window, "current_result", None)
        try:
            result = original_show_result(window, payload, *args, **kwargs)
        except Exception:
            LOGGER.exception("quote result could not be applied")
            settle_quote_request(window, "rejected")
            window.show_error("报价结果未能应用，请重试。")
            return
        if getattr(window, "current_result", None) is previous or not isinstance(getattr(window, "current_result", None), dict):
            settle_quote_request(window, "rejected")
            if getattr(window, "_scheme2_add_after_calculate", False):
                window.show_error("报价结果未采用，请检查当前配置后重新加入报价。")
            return result
        settle_quote_request(window, "accepted")
        _stamp_quote_result_signature(window)
        if hasattr(window, "quote_right_stack"):
            window.quote_right_stack.setCurrentIndex(0)
        if window._scheme2_add_after_calculate and isinstance(getattr(window, "current_result", None), dict):
            _set_add_progress(window, 5, "报价完成，正在生成清单行")
            window._scheme2_add_after_calculate = False
            window.scheme2_add_button.setEnabled(True)
            window.scheme2_add_button.setText("加入报价清单")
            epoch = getattr(window, "_scheme2_calculation_epoch", 0)
            QTimer.singleShot(0, lambda: _finish_add(window)
                              if epoch == getattr(window, "_scheme2_calculation_epoch", 0) else None)
        return result

    def show_error(window, message):
        sender = window.sender()
        if (getattr(window, "_scheme2_calculation_paused", False) or getattr(sender, "_client_cancelled", False)
                or not quote_request_is_current(window, sender)):
            return
        settle_quote_request(window, "failed")
        window._scheme2_add_after_calculate = False
        if hasattr(window, "scheme2_add_button"):
            window.scheme2_add_button.setEnabled(True)
            window.scheme2_add_button.setText("重试")
            progress = getattr(window, "scheme2_add_progress", None)
            step = int(progress.property("step") or 3) if progress is not None else 3
            _set_add_progress(window, step, f"失败：{message}", failed=True)
        return original_show_error(window, message)

    def refresh(window):
        _refresh_cost_table(window)
        _refresh_quote_page(window)
        _sync_completion(window)
        _schedule_order_workspace_save(window)

    def apply_drawing(window, item):
        _confirm_scheme2_recognition(item, window._scheme2_specification_parser)
        controls = {
            "dimensions": getattr(window, "quote_spec_edit", None),
            "material": getattr(window, "material_combo", None),
            "coating": getattr(window, "coating_combo", None),
            "color": getattr(window, "scheme2_color_combo", None),
        }
        preserved = {}
        preserved_axes = None
        for key in getattr(window, "scheme2_manual_fields", set()):
            control = controls.get(key)
            if isinstance(control, QLineEdit):
                preserved[key] = control.text()
                if key == "dimensions":
                    preserved_axes = tuple(spin.value() for spin in (window.width_spin, window.height_spin, window.depth_spin))
            elif isinstance(control, QComboBox):
                preserved[key] = control.currentIndex()
        overwrite = True
        if preserved and window.isVisible():
            answer = QMessageBox.question(
                window,
                "保留人工修改",
                "当前尺寸、材质、表面处理或颜色包含人工修改。\n是否使用新图纸的 AI 识别结果覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            overwrite = answer == QMessageBox.StandardButton.Yes
        result = original_apply_drawing(window, item)
        if not overwrite:
            for key, value in preserved.items():
                control = controls.get(key)
                if isinstance(control, QLineEdit):
                    control.setText(value)
                elif isinstance(control, QComboBox) and value >= 0:
                    control.setCurrentIndex(value)
            if preserved_axes is not None:
                for spin, value in zip((window.width_spin, window.height_spin, window.depth_spin), preserved_axes):
                    with QSignalBlocker(spin):
                        spin.setValue(value)
        else:
            window.scheme2_manual_fields.clear()
            if item.get("dimension_review_required"):
                # The core returns early for missing dimensions. Its prior
                # visible size and cached quote must not survive that return.
                window.quote_spec_edit.clear()
                evidence = item.get("dimension_recognition") or {}
                partial = evidence.get("partial") or {}
                placeholder = evidence.get("review_display_specification") or "*".join(
                    f"{partial[axis]:g}" if axis in partial else "?" for axis in ("W", "D", "H"))
                window.quote_spec_edit.setPlaceholderText(placeholder)
                window.quote_spec_edit.setToolTip(dimension_review_hint(item))
                window.clear_quote_result()
            else:
                window.quote_spec_edit.setPlaceholderText("宽*深*高（mm）")
                window.quote_spec_edit.setToolTip("")
            for key in ("dimensions", "material", "coating"):
                _mark_ai(window, key)
            recognized_color = str(item.get("color") or item.get("color_name") or item.get("ral_color") or "").strip()
            color = getattr(window, "scheme2_color_combo", None)
            if recognized_color and isinstance(color, QComboBox):
                matched = color.findText(recognized_color, Qt.MatchFlag.MatchContains)
                if matched >= 0:
                    color.setCurrentIndex(matched)
            _mark_ai(window, "color")
        model = getattr(window, "scheme2_name_edit", None)
        if isinstance(model, QLineEdit):
            source = str(item.get("source_path") or item.get("file_path") or item.get("filename") or "")
            stem = Path(source).stem if source else ""
            if stem:
                model.setText(stem)
        _apply_recognized_attachments(window, item)
        _sync_completion(window)
        return result

    def add(window, *args, **kwargs):
        if not _prepare_recognized_dimensions(window) or not _synchronize_active_drawing_confirmation(window):
            return
        before = len(window.draft_items)
        position = deepcopy(getattr(window, '_door_position', None))
        manual_names = bool(getattr(window, '_attachment_names_manual_only', False))
        source = source_configuration(getattr(window, 'active_drawing', None),
                                      window.notes_text.toPlainText())
        editing = getattr(window, '_scheme2_edit_item', None)
        if isinstance(editing, dict):
            source['quote_configuration'] = {**source_configuration(editing)['quote_configuration'],
                                             **source['quote_configuration']}
            source['quote_remark_source'] = source['quote_remark_source'] or editing.get('quote_remark_source','')
            if window.notes_text.toPlainText().strip() == str(editing.get('final_remark') or '').strip():
                source['quote_remark_source'] = editing.get('quote_remark_source','')
        result = original_add(window, *args, **kwargs)
        if len(window.draft_items) > before:
            window.draft_items[-1]['door_position'] = position
            window.draft_items[-1].update(source)
            if manual_names:
                window.draft_items[-1]['attachment_selection_mode'] = 'manual_names'
        _sync_completion(window)
        return result

    def calculate(window, *args, **kwargs):
        if not _prepare_recognized_dimensions(window):
            return
        return original_calculate(window, *args, **kwargs)

    def load_draft_item(window, item):
        # Legacy 1/1 data has one canonical orientation; do not borrow the
        # previous edited cabinet's front/rear choice when reopening it.
        window._door_position = None
        window._attachment_names_manual_only = item.get('attachment_selection_mode') == 'manual_names'
        result = original_load_draft_item(window, item)
        with QSignalBlocker(window.thickness_surcharge_coefficient_spin):
            window.thickness_surcharge_coefficient_spin.setValue(thickness_surcharge_coefficient(item))
        window._sync_thickness_coefficient_state()
        window.refresh_discounted_totals()
        from layout_refresh import _allowed_door_combinations, MANUAL_DOOR_SELECTION
        counts = (int(item.get('single_door_count') or 0), int(item.get('double_door_count') or 0))
        if counts in _allowed_door_combinations(window):
            window.set_door_counts(*counts)
            window._door_selection_mode = MANUAL_DOOR_SELECTION
        window._door_position = deepcopy(item.get('door_position'))
        _sync_door_position_controls(window)
        _refresh_scheme2_ganged_ui(window)
        return result

    def company_catalog_loaded(window, *args, **kwargs):
        result = original_company_catalog_loaded(window, *args, **kwargs)
        _restore_custom_companies(getattr(window, "scheme2_company", None))
        return result

    prior_thickness_reset = cls.reset_current_cabinet
    def reset_with_thickness_coefficient(window, *args, **kwargs):
        result = prior_thickness_reset(window, *args, **kwargs)
        control = getattr(window, 'thickness_surcharge_coefficient_spin', None)
        if control is not None:
            with QSignalBlocker(control): control.setValue(10)
        return result
    cls.reset_current_cabinet = reset_with_thickness_coefficient
    cls.__init__ = init
    cls.load_catalogs = load_catalogs
    cls.resizeEvent = resize
    cls.confirm_and_export = confirm_and_export
    cls.closeEvent = close
    cls.show_section = section
    cls.show_result = show_result
    cls.show_error = show_error
    cls.refresh_summary = refresh
    cls._apply_confirmed_drawing_to_quote = apply_drawing
    cls.add_current_to_summary = add
    cls.calculate = calculate
    cls.load_draft_item = load_draft_item
    if callable(original_company_catalog_loaded):
        cls.company_catalog_loaded = company_catalog_loaded
